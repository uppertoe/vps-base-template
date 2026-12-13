# Setting up your organisation's server

This guide is for the person in your organisation who sets up the server
with the help of an AI assistant. The assistant does the technical work
through each provider's website and tools. Five things fall to you, because
each one is an account, a payment or a decision that belongs to your
organisation.

You will need about an hour, the organisation's email address and the
organisation's payment card. You can stop at any point and carry on another
day. When you come back, ask the assistant to continue the setup, and it
will check what has already been done before it starts.

## 1. Create the vault and the accounts

Your organisation keeps every login in one shared vault in a password
manager, such as 1Password or Bitwarden. Create the vault first, and share
it with at least one other person in the organisation, so that the estate
never depends on you alone.

Then open three accounts, each with the organisation's email address and
card, and save each login in the vault:

- **GitHub**, where the server's settings are kept. The assistant will tell
  you which organisation name to create.
- **AWS** (Amazon Web Services), which holds the domain name, the backups and
  the sign-in emails. Turn on multi-factor authentication for the root user
  when AWS offers it.
- **BinaryLane**, an Australian company that runs the server itself.

When you save each account, also note the month and year printed on the
card. The assistant records them, and the server will warn you a month
before the card expires.

## 2. Make the BinaryLane token

Sign in to BinaryLane's control panel (mPanel) and open the **Developer API**
page at <https://home.binarylane.com.au/api-info>. Select **Create Token**,
name it `backbar-commissioning`, then select **Create**. BinaryLane shows the
token once. Copy it, return to the assistant, and paste it when the
assistant asks for it. The text you paste will not appear on the screen.

The token gives full control of the BinaryLane account, so do not paste it
anywhere else. The assistant stores it in encrypted form in the
organisation's repository, and never on the server.

## 3. Approve the domain name

The assistant will suggest a domain name, show its price and register it for
five years with automatic renewal. Before it does, you will be asked to type
the domain name yourself. Typing it is your approval of the purchase.

For a name ending in `.com.au` or `.net.au`, have the organisation's ABN ready.
Once the name is registered, the registry sends a verification email to the
organisation's address. Open that email and follow its link within a few
days, or the registry may suspend the name.

If your organisation wants a name ending in `.org.au`, register it with an
Australian registrar such as VentraIP, then ask the assistant to connect it.
AWS does not sell `.org.au` names.

## 4. Sign in to AWS when asked

Whenever the assistant needs to work in AWS, it will run `aws login`, and
your browser will open AWS's sign-in page. Sign in with the AWS account from
the vault and approve the request. The sign-in lasts a few hours, so no
permanent AWS password or key is stored on your computer.

## 5. Subscribe to the alerts

Install the **ntfy** app on your phone. At the end of the setup, the assistant
shows two QR codes. Scan each one in the ntfy app to add its subscription:

- the first carries the server's own alerts, such as a full disk, a failed
  backup or a card that is about to expire;
- the second carries one alert only, which AWS sends if the server stops
  reporting in for fifteen minutes.

Ask another person in the organisation to subscribe too, so that an alert
does not depend on one phone.

## When something stops the setup

If BinaryLane or AWS asks you to verify your identity or your payment
details, complete their request, then ask the assistant to continue.

If AWS has not yet allowed the organisation to send email, the server still
starts, and the sign-in emails begin once AWS grants access. The assistant
will tell you when that request has been made and when it is granted.

If you are unsure whether a step was completed, ask the assistant to check
the setup. It reads the current state from each provider and lists what
remains.
