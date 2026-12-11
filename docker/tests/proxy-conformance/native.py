"""Native-host prerequisites and exact fixture membership; no requests or lifecycle."""
import ipaddress
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
from urllib.parse import urlsplit


class UnsupportedEnvironment(RuntimeError):
    """The declared test environment cannot be established; no fallback."""


def controller_environment():
    if sys.platform != "linux":
        raise UnsupportedEnvironment("Native Linux controller required; Docker Desktop is unsupported")
    try:
        if any(Path(p).exists() for p in ("/.dockerenv", "/run/.containerenv", "/run/systemd/container")):
            raise UnsupportedEnvironment("Containerized controllers are unsupported")
        result = subprocess.run(["systemd-detect-virt", "--container"], capture_output=True, text=True, timeout=5)
        if result.returncode != 1 or result.stdout.strip() != "none":
            raise UnsupportedEnvironment("Cannot establish a non-containerized controller")
        for kind in ("net", "pid", "user", "mnt"):
            if os.readlink(f"/proc/self/ns/{kind}") != os.readlink(f"/proc/1/ns/{kind}"):
                raise UnsupportedEnvironment("Controller must share the host namespaces")
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UnsupportedEnvironment("Cannot inspect native controller prerequisites") from error
    return {"controller": "native-linux", "container_detection": "none", "host_namespaces": "matched"}


def daemon_information(info):
    if (info.get("OSType") != "linux" or "desktop" in str(info.get("OperatingSystem", "")).lower()
            or "desktop" in str(info.get("Name", "")).lower()
            or any("rootless" in str(x).lower() for x in info.get("SecurityOptions", []))):
        raise UnsupportedEnvironment("Native rootful Docker required; Desktop/rootless are unsupported")
    return {"daemon_information": "native-rootful"}


def rejected_peer_details(pid, uid):
    """Report only fixed fields for the peer observed on the verified socket."""
    details = {"pid": pid, "uid": uid, "comm": None, "namespace_matches": {}}
    if pid <= 0:
        return details
    try:
        comm = Path(f"/proc/{pid}/comm").read_text().strip()
        details["comm"] = comm if comm in ("dockerd", "systemd") else "other"
    except (OSError, UnicodeError):
        pass
    for kind in ("net", "pid", "user"):
        try:
            match = os.readlink(f"/proc/{pid}/ns/{kind}") == os.readlink(f"/proc/self/ns/{kind}")
        except OSError:
            match = None
        details["namespace_matches"][kind] = match
    return details


def daemon_peer(endpoint, rejected=None):
    path = Path(urlsplit(endpoint).path)
    credentials = None
    try:
        if path.resolve() != Path("/run/docker.sock"):
            raise UnsupportedEnvironment("Only the native /run/docker.sock endpoint is supported")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(5)
            peer.connect(str(path))
            pid, uid, _gid = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            credentials = pid, uid
        if uid != 0 or pid <= 0 or Path(f"/proc/{pid}/comm").read_text().strip() != "dockerd":
            raise UnsupportedEnvironment("Socket peer is not the local rootful Docker daemon")
        for kind in ("net", "pid", "user"):
            if os.readlink(f"/proc/{pid}/ns/{kind}") != os.readlink(f"/proc/self/ns/{kind}"):
                raise UnsupportedEnvironment("Docker daemon must share the controller host namespaces")
    except (UnsupportedEnvironment, OSError, ValueError) as error:
        if rejected is not None and credentials is not None:
            rejected.update(rejected_peer_details(*credentials))
        if isinstance(error, UnsupportedEnvironment):
            raise
        raise UnsupportedEnvironment("Cannot verify the local Docker daemon peer and namespaces") from error
    return {"daemon": "local-rootful-dockerd", "daemon_pid": pid, "host_namespaces": "matched"}


def fixture_target(network, containers, network_id, container_ids, network_name, label, owner, bridge_name):
    """Validate both ends of the exact network membership, not just a private IP."""
    def require(condition):
        if not condition:
            raise ValueError("Fixture network/container membership is not the expected isolated topology")
    require(bool(re.fullmatch(r"[a-f0-9]{64}", network_id)))
    require(len(container_ids) == 2 and len(set(container_ids.values())) == 2
            and set(container_ids) == {"proxy", "upstream"}
            and all(re.fullmatch(r"[a-f0-9]{64}", value) for value in container_ids.values()))
    require(network.get("Id") == network_id and network.get("Name") == network_name
            and network.get("Labels", {}).get(label) == owner
            and network.get("Driver") == "bridge" and network.get("Scope") == "local"
            and network.get("Internal") is True and network.get("EnableIPv6") is False)
    options = network.get("Options") or {}
    require(options.get("com.docker.network.bridge.name") == bridge_name)
    require(options.get("com.docker.network.bridge.gateway_mode_ipv4", "nat") == "nat"
            and options.get("com.docker.network.bridge.gateway_mode_ipv6", "nat") == "nat")
    configs = network.get("IPAM", {}).get("Config", [])
    require(len(configs) == 1)
    subnet = ipaddress.IPv4Network(configs[0]["Subnet"], strict=True)
    private = [ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    require(any(subnet.subnet_of(block) for block in private))
    gateway = ipaddress.IPv4Address(configs[0]["Gateway"])
    require(gateway in subnet and gateway not in (subnet.network_address, subnet.broadcast_address))
    peers = network.get("Containers", {})
    require(set(peers) == set(container_ids.values()) and set(containers) == set(container_ids))
    addresses = {}
    for role, identifier in container_ids.items():
        item = containers[role]
        require(item.get("Id") == identifier and item.get("Config", {}).get("Labels", {}).get(label) == owner
                and item.get("State", {}).get("Status") == "running")
        host = item.get("HostConfig", {})
        require(host.get("NetworkMode") == network_name and not host.get("PublishAllPorts")
                and not host.get("PortBindings"))
        settings = item.get("NetworkSettings", {})
        require(all(not bindings for bindings in (settings.get("Ports") or {}).values()))
        attachments = settings.get("Networks", {})
        require(set(attachments) == {network_name})
        attachment = attachments[network_name]
        address = ipaddress.IPv4Address(attachment["IPAddress"])
        peer = peers[identifier]
        require(attachment.get("NetworkID") == network_id
                and attachment.get("EndpointID") == peer.get("EndpointID")
                and bool(attachment.get("EndpointID"))
                and attachment.get("GlobalIPv6Address", "") == ""
                and address in subnet and address not in (subnet.network_address, subnet.broadcast_address, gateway)
                and peer.get("IPv4Address") == f"{address}/{subnet.prefixlen}")
        addresses[role] = str(address)
    require(len(set(addresses.values())) == 2)
    return {"address": addresses["proxy"], "http": 80, "https": 443, "transport": "owned-internal-ipv4"}


def bridge_binding(network, target, name, links, addresses, routes):
    """Cross-check the owned bridge against kernel link, local address and route."""
    def require(condition):
        if not condition:
            raise UnsupportedEnvironment("Owned bridge link/address/route could not be established")
    require(bool(re.fullmatch(r"pc[a-f0-9]{12}", name)))
    require(network.get("Options", {}).get("com.docker.network.bridge.name") == name)
    require(len(links) == len(addresses) == len(routes) == 1)
    link, address, route = links[0], addresses[0], routes[0]
    index = link.get("ifindex")
    require(type(index) is int and index > 0 and link.get("ifname") == name
            and link.get("linkinfo", {}).get("info_kind") == "bridge" and "UP" in link.get("flags", []))
    require(address.get("ifname") == name and address.get("ifindex") == index)
    subnet = ipaddress.IPv4Network(network["IPAM"]["Config"][0]["Subnet"])
    gateway = network["IPAM"]["Config"][0]["Gateway"]
    v4 = [row for row in address.get("addr_info", []) if row.get("family") == "inet"]
    require(len(v4) == 1 and v4[0].get("local") == gateway and v4[0].get("prefixlen") == subnet.prefixlen)
    require(route.get("dev") == name and route.get("dst") == target["address"]
            and route.get("prefsrc") == gateway and not route.get("gateway")
            and route.get("type", "unicast") == "unicast")
    return {"device": name, "ifindex": index, "source": gateway}


def require_unused_bridge(name):
    try:
        if any(existing == name for _index, existing in socket.if_nameindex()):
            raise UnsupportedEnvironment("Run-specific bridge name already exists")
    except OSError as error:
        raise UnsupportedEnvironment("Cannot establish an unused bridge name") from error
