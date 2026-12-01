# Deploy Resume Studio on Oracle Cloud Always Free

This guide uses one Ubuntu 24.04 ARM virtual machine (VM), a free Duck DNS name, Caddy for HTTPS and a password, and a systemd service to run the application. Commands in sections 3 onward run on the VM unless stated otherwise. Console labels may change.

The app currently processes one resume at a time. Ten people can submit batches, but later batches wait in the queue. Free hosting does not include the Coforge AI gateway: confirm that your gateway key is authorized, that the VM can reach it, and that its usage is covered. Test representative resumes, including scans, on ARM before relying on the deployment. Oracle can reclaim an idle free instance; back up anything you need to keep.

## 1. Create an Oracle Cloud account

1. Sign up at <https://signup.oraclecloud.com/>. Oracle generally requires a phone number and payment card for verification. Read the account terms and do not upgrade to a paid account if you want to avoid pay-as-you-go charges.
2. Choose your **home region** carefully, preferably close to your users. Always Free compute must be created in the home region.
3. Sign in to the Oracle Cloud Console. Always Free resources and the time-limited free trial are different: select Always Free eligible resources throughout.

## 2. Create the VM

1. In the console, open **Compute → Instances → Create instance**. Name it `resume-studio`.
2. Under **Image and shape**, choose an **Always Free eligible Ubuntu 24.04** image and the **VM.Standard.A1.Flex** shape. Select **2 OCPUs** and **12 GB memory**. Oracle's current Always Free A1 allocation is 1,500 OCPU-hours and 9,000 GB-hours per month across the tenancy, equivalent to this configuration for an Always Free tenancy. If you already use A1 resources, reduce the allocation accordingly. Confirm the estimate and Always Free eligibility in the console before creating it.
3. Under networking, create a virtual cloud network and a **public subnet**, and assign a **public IPv4 address**. Leave the boot volume at the default Always Free eligible size and avoid paid add-ons.
4. Under **Add SSH keys**, select **Generate a key pair for me** and download the private key. Store it securely on your Windows PC; never upload it to GitHub or share it. Create the instance and wait for **Running**. Note its **Public IP address**.
5. If Oracle reports **out of host capacity**, try another availability domain in the home region, if offered, or try later. Capacity is not guaranteed; do not upgrade to paid merely to follow this guide.

## 3. Connect from Windows

Open PowerShell on your own PC. Replace the example key path and IP address with your actual values:

```powershell
ssh -i "C:\Users\YOUR-WINDOWS-USER\Downloads\ssh-key.key" ubuntu@YOUR_PUBLIC_IP
```

The first time, check the host fingerprint through Oracle's console or another trusted channel, then type `yes` if it matches. The prompt will change to something like `ubuntu@resume-studio:~$`. All following shell commands are entered there. If SSH fails, check the IP, the downloaded key, the username `ubuntu`, and the VCN security rule for TCP port 22. Restrict SSH to your own public IP where practical.

## 4. Install the application

Run these commands on the VM:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip libreoffice-writer curl ca-certificates
cd /home/ubuntu
git clone https://github.com/chityalasrakshin/ResumeAutomation2.git
cd ResumeAutomation2
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

The install may take several minutes. The requirements file installs the project and resolves compatible dependencies; ARM compatibility has not been tested on an Oracle VM. If installation fails, save the error and resolve it before continuing. Do not paste API keys into error reports.

Create a private configuration file:

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

In the editor, put your real gateway key after `API_KEY=`. Set `FALLBACK_API_KEY` if you have one. Confirm `API_URL` and `MODEL_NAME` are correct for your gateway and set `STUDIO_SECURE_COOKIE=true`. Leave the remaining settings at their defaults initially. Save with **Ctrl+O**, Enter, then exit with **Ctrl+X**. Never commit or share `.env`; it is ignored by Git. The service loads it from the project directory.

Start the application as a service:

```bash
sudo cp deploy/oracle/resume-studio.service /etc/systemd/system/resume-studio.service
sudo systemctl daemon-reload
sudo systemctl enable --now resume-studio
sudo systemctl status resume-studio --no-pager
curl http://127.0.0.1:8000/health
```

The service should say `active (running)` and the health command should return `{"status":"ok"}`. If it does not, inspect `sudo journalctl -u resume-studio -n 100 --no-pager` before proceeding. Health checks do not test the AI gateway, OCR, or LibreOffice.

## 5. Create a free domain name

1. Visit <https://www.duckdns.org/> on your PC and sign in using one of its offered login providers.
2. Create an available subdomain, for example `my-resume-studio.duckdns.org`. In the Duck DNS dashboard set its IPv4 address to the VM's public IP and save it. Do not publish your Duck DNS token.
3. On the VM, check that DNS returns the VM IP, replacing the name:

```bash
getent ahostsv4 my-resume-studio.duckdns.org
```

Wait a few minutes and retry if it has not propagated. If your VM's public IP changes later, update Duck DNS. You can use your own domain instead if you already have one; create an A record pointing at the VM.

## 6. Open ports for HTTPS

In the OCI console, open your instance, follow its **Subnet** link, then open the subnet's security list (or the network security group if you chose one). Add **stateful ingress rules** for TCP ports **80** and **443**, with source CIDR `0.0.0.0/0`. Keep the SSH rule for port 22; limit its source to your own IP where possible. Do not open port 8000 to the internet.

Oracle's Ubuntu images can also have host firewall rules. First inspect them:

```bash
sudo iptables -L INPUT -n --line-numbers
sudo ufw status
```

If the INPUT chain has a reject rule, insert explicit allows **before** it and persist them:

```bash
sudo iptables -I INPUT 1 -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 1 -p tcp --dport 443 -j ACCEPT
sudo apt install -y iptables-persistent
sudo netfilter-persistent save
```

If UFW is active, also run `sudo ufw allow 80/tcp` and `sudo ufw allow 443/tcp`. Do not enable or reset a firewall remotely without first ensuring SSH remains allowed. OCI networking and the VM firewall are separate; both must allow the ports.

## 7. Install Caddy and require a password

Install Caddy using its official Ubuntu package:

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install -y caddy
```

Generate a strong password hash. Enter the password when prompted; keep the password in a password manager and copy the resulting hash:

```bash
caddy hash-password
```

Create the Caddy configuration from the example:

```bash
sudo cp /home/ubuntu/ResumeAutomation2/deploy/oracle/Caddyfile.example /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile
```

Replace `YOUR-NAME.duckdns.org` with your actual domain and `REPLACE_WITH_PASSWORD_HASH` with the complete hash. You may change `resumeadmin` to your desired username. For individual credentials, add a separate `username hash` line inside `basic_auth` for each person. Save with **Ctrl+O**, Enter, and **Ctrl+X**. Do not place a plaintext password in the file.

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
sudo systemctl status caddy --no-pager
```

On your PC, visit `https://YOUR-NAME.duckdns.org`. Caddy obtains a free TLS certificate automatically when DNS and ports 80/443 work. Sign in with the username and password you configured. HTTPS must work before entering credentials or uploading resumes. Caddy's basic authentication limits access but does not provide user administration, account lockout, or MFA; protect credentials and consider an organization-approved identity-aware gateway for sensitive production use.

## 8. Verify with real users

1. Upload a sample DOCX and confirm conversion, preview, and download. Repeat with a searchable PDF and a scanned resume to check OCR. Verify output against the source.
2. Have up to ten users submit representative files around the same time. Check that each gets their own result and measure the longest wait. One batch may contain up to five files. Results expire after 24 hours by default.
3. If conversion fails, check `sudo journalctl -u resume-studio -n 100 --no-pager`, the gateway URL/key, outbound network access, and LibreOffice. If the website or certificate fails, check `sudo journalctl -u caddy -n 100 --no-pager`, DNS and both firewall layers.

## 9. Updating and maintaining the server

To deploy future commits, SSH into the VM and run:

```bash
cd /home/ubuntu/ResumeAutomation2
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
sudo cp deploy/oracle/resume-studio.service /etc/systemd/system/resume-studio.service
sudo systemctl daemon-reload
sudo systemctl restart resume-studio
sudo systemctl status resume-studio --no-pager
```

Schedule updates when no conversions are running: restarting interrupts active work. The `.env` file and the app's default data directory (`/home/ubuntu/.local/share/Coforge/ResumeStudio`) are outside tracked Git content. Keep appropriate secure backups of configuration and any data you must retain, and test restoration. Backups may contain resumes and secrets. Keep Ubuntu and dependencies updated, monitor disk usage and Oracle's free-tier limits, and check your organization's rules for placing candidate information in cloud services and the configured AI gateway.

References: [Oracle Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm), [Oracle's first Linux instance tutorial](https://docs.oracle.com/en-us/iaas/Content/Compute/tutorials/first-linux-instance/overview.htm), [Caddy installation](https://caddyserver.com/docs/install), and [Caddy basic authentication](https://caddyserver.com/docs/caddyfile/directives/basic_auth).
