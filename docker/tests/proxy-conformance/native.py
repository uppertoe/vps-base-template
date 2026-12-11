"""Native-host prerequisites and exact fixture membership; no requests or lifecycle."""
import ipaddress
import os
from pathlib import Path
import re
import socket
import stat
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


DOCKER_SOCKET = Path("/run/docker.sock")
DOCKER_SOCKET_PATHS = ("/run/docker.sock", "/var/run/docker.sock")


def systemd_properties(unit, keys):
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "--system", "show", "--all",
             *[f"--property={key}" for key in keys], unit],
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            capture_output=True, text=True, timeout=5, check=True,
        )
    except (subprocess.SubprocessError, UnicodeError):
        raise UnsupportedEnvironment("Cannot read the fixed Docker systemd units") from None
    rows = [line.partition("=") for line in result.stdout.splitlines()]
    values = {key: value for key, separator, value in rows if separator == "=" and key in keys}
    if len(rows) != len(keys) or values.keys() != set(keys):
        raise UnsupportedEnvironment("Docker systemd unit properties are missing or ambiguous")
    return values


def socket_node_identity():
    node = DOCKER_SOCKET.lstat()
    if node.st_uid != 0 or not stat.S_ISSOCK(node.st_mode):
        raise UnsupportedEnvironment("Docker socket node is not a root-owned Unix socket")
    return node.st_dev, node.st_ino, node.st_ctime_ns


def listening_inode(rows, path, rejected=None):
    matches = []
    counts = {name: dict.fromkeys(
        ("rows", "accept_flag", "stream_type", "unconnected_state", "valid_inode", "listener_rows"), 0)
        for name in DOCKER_SOCKET_PATHS}
    for line in rows:
        columns = line.removesuffix("\n").split(maxsplit=7)
        if len(columns) != 8 or columns[7] not in counts:
            continue
        name = columns[7]
        checks = {
            "accept_flag": columns[3] == "00010000",
            "stream_type": columns[4] == "0001",
            "unconnected_state": columns[5] == "01",
            "valid_inode": bool(re.fullmatch(r"[1-9][0-9]*", columns[6])),
        }
        tally = counts[name]
        tally["rows"] += 1
        for check, matched in checks.items():
            tally[check] += int(matched)
        if all(checks.values()):
            tally["listener_rows"] += 1
            matches.append((name, columns[6]))
    if len(matches) != 1 or matches[0][0] != path:
        if rejected is not None:
            rejected.update(configured_path=path if path in DOCKER_SOCKET_PATHS else None,
                            paths=counts)
        raise UnsupportedEnvironment("Cannot establish a unique listening Docker socket inode")
    return matches[0][1]


def owns_socket(pid, inode):
    target = f"socket:[{inode}]"
    for descriptor in Path(f"/proc/{pid}/fd").iterdir():
        try:
            if os.readlink(descriptor) == target:
                return True
        except FileNotFoundError:
            # An unrelated file descriptor may close while the directory is read.
            continue
    return False


def activated_daemon(listener_rejected=None):
    node = socket_node_identity()
    socket_keys = ("Id", "LoadState", "ActiveState", "SubState", "Accept", "Listen", "Triggers")
    unit = systemd_properties("docker.socket", socket_keys)
    listen = unit["Listen"].removesuffix(" (Stream)")
    if (unit["Id"] != "docker.socket" or unit["LoadState"] != "loaded"
            or unit["ActiveState"] != "active" or unit["SubState"] not in ("listening", "running")
            or unit["Accept"] != "no" or unit["Triggers"] != "docker.service"
            or unit["Listen"] != f"{listen} (Stream)" or listen not in DOCKER_SOCKET_PATHS
            or Path(listen).resolve() != DOCKER_SOCKET):
        raise UnsupportedEnvironment("docker.socket is not the active fixed local activation socket")

    service_keys = ("Id", "LoadState", "ActiveState", "SubState", "TriggeredBy", "MainPID")
    service = systemd_properties("docker.service", service_keys)
    if (service["Id"] != "docker.service" or service["LoadState"] != "loaded"
            or service["ActiveState"] != "active" or service["SubState"] != "running"
            or service["TriggeredBy"] != "docker.socket"
            or not re.fullmatch(r"[1-9][0-9]{0,9}", service["MainPID"])
            or service["MainPID"] == "1"):
        raise UnsupportedEnvironment("docker.service is not the running activated Docker service")
    pid = int(service["MainPID"])
    proc = Path(f"/proc/{pid}")
    uid_rows = [line.split()[1:] for line in (proc / "status").read_text().splitlines()
                if line.startswith("Uid:")]
    if (uid_rows != [["0", "0", "0", "0"]] or (proc / "comm").read_text().strip() != "dockerd"
            or Path(os.readlink(proc / "exe")).name != "dockerd"):
        raise UnsupportedEnvironment("docker.service MainPID is not a rootful dockerd")

    for owner in (1, pid):
        for kind in ("net", "pid", "user"):
            if os.readlink(f"/proc/{owner}/ns/{kind}") != os.readlink(f"/proc/self/ns/{kind}"):
                raise UnsupportedEnvironment("Activated Docker must share the controller host namespaces")

    # The listening descriptor is duplicated into dockerd; its socket inode
    # must be held by both systemd and the service in the host socket table.
    with Path("/proc/self/net/unix").open() as rows:
        inode = listening_inode(rows, listen, listener_rejected)
    if not owns_socket(1, inode) or not owns_socket(pid, inode):
        raise UnsupportedEnvironment("systemd and dockerd do not hold the same Docker listener")
    if (socket_node_identity() != node
            or systemd_properties("docker.service", service_keys) != service):
        raise UnsupportedEnvironment("Activated Docker identity changed during verification")
    return pid


def daemon_peer(endpoint, rejected=None, listener_rejected=None):
    path = Path(urlsplit(endpoint).path)
    credentials = None
    try:
        if path.resolve() != DOCKER_SOCKET:
            raise UnsupportedEnvironment("Only the native /run/docker.sock endpoint is supported")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(5)
            peer.connect(str(path))
            pid, uid, _gid = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            credentials = pid, uid
        if uid != 0 or pid <= 0:
            raise UnsupportedEnvironment("Socket peer is not the local rootful Docker daemon")
        comm = Path(f"/proc/{pid}/comm").read_text().strip()
        if pid == 1 and comm == "systemd":
            daemon_pid = activated_daemon(listener_rejected)
            return {"daemon": "local-rootful-dockerd", "daemon_pid": daemon_pid,
                    "host_namespaces": "matched", "socket_activation": "systemd-verified"}
        if comm != "dockerd":
            raise UnsupportedEnvironment("Socket peer is not the local rootful Docker daemon")
        for kind in ("net", "pid", "user"):
            if os.readlink(f"/proc/{pid}/ns/{kind}") != os.readlink(f"/proc/self/ns/{kind}"):
                raise UnsupportedEnvironment("Docker daemon must share the controller host namespaces")
    except (UnsupportedEnvironment, OSError, ValueError) as error:
        if rejected is not None and credentials is not None:
            rejected.update(rejected_peer_details(*credentials))
        if isinstance(error, UnsupportedEnvironment):
            raise
        raise UnsupportedEnvironment("Cannot verify the local Docker daemon peer and namespaces") from None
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
