# Deploying SubGuard to PythonAnywhere (free plan)

This puts SubGuard online at `https://YOURNAME.pythonanywhere.com`. Replace `YOURNAME` everywhere below with your PythonAnywhere username.

## What the free plan can and cannot do

| | Free plan |
| --- | --- |
| Website | One web app, served over HTTPS. |
| Staying online | The web app switches off after one month unless you log in and select **Run until 1 month from today** on the Web page. PythonAnywhere emails a warning first. |
| Scheduled tasks | None on accounts created after 15 January 2026. This is why a daily GitHub job triggers the reminders (step 7). |
| Email | Only Gmail's SMTP server can be reached. |
| Database | The SQLite file works as it is. Disk space is 512 MB. |

## 1. Create the account

Sign up for a free "Beginner" account at https://www.pythonanywhere.com and confirm your email address.

## 2. Copy the project from GitHub

On the **Consoles** page, start a **Bash** console and run:

```bash
git clone https://github.com/bobbyyjerry/SubGuard.git
```

```bash
cd SubGuard && mkvirtualenv --python=/usr/bin/python3.13 subguard
```

```bash
pip install -r requirements.txt
```

## 3. Create the settings file

Still in the Bash console, inside the `SubGuard` folder:

```bash
cp .env.example .env && chmod 600 .env
```

Print two fresh secrets. The first is for `SECRET_KEY`, the second for `REMINDER_TRIGGER_TOKEN`:

```bash
python -c "import secrets; print(secrets.token_hex(32)); print(secrets.token_urlsafe(48))"
```

Open `.env` in PythonAnywhere's editor (**Files** page → `SubGuard` → `.env`) and set these lines. Remove the `#` in front of any you use.

```
FLASK_DEBUG=0
FLASK_CONFIG=production
SECRET_KEY=the first value printed above
REMINDER_TRIGGER_TOKEN=the second value printed above

MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_SECURITY=starttls
MAIL_USERNAME=your Gmail address
MAIL_PASSWORD=a Gmail app password
MAIL_DEFAULT_SENDER="SubGuard <your Gmail address>"
```

A Gmail **app password** is a 16-letter password made for one app. Create it at https://myaccount.google.com/apppasswords (your Google account needs 2-Step Verification switched on). Never use your normal Gmail password here, and never put any of these values in Git or in a chat.

You can leave the `MAIL_` lines out for now. The site works without them; it just sends no emails.

### Brevo HTTPS email if Gmail SMTP disconnects

Verify a sender in Brevo and create an API key for sending transactional email. PythonAnywhere allowlists `api.brevo.com` on free accounts. [PythonAnywhere allowlist](https://www.pythonanywhere.com/whitelist/) · [Brevo sender setup](https://help.brevo.com/hc/en-us/articles/208836149-Create-a-new-sender-From-name-and-From-email) · [Brevo API keys](https://help.brevo.com/hc/en-us/articles/209467485-Create-and-manage-your-API-keys)

Set these values in the hosted `.env`, using the sender address you verified in Brevo.

```dotenv
MAIL_TRANSPORT=brevo
MAIL_DEFAULT_SENDER="SubGuard <you@example.com>"
BREVO_API_KEY=your-brevo-api-key
```

After initializing the database, add an active test subscription due tomorrow and run `python -m flask --app wsgi reminders --once` in the `subguard` virtual environment. Check the inbox for the email address on your SubGuard account. Reload the web app before testing the scheduled workflow.

## 4. Create the database

```bash
flask init-db
```

It should print `Database tables are ready.`

## 5. Create the web app

On the **Web** page:

1. Select **Add a new web app** → **Manual configuration** → **Python 3.13**.
2. Under **Virtualenv**, enter `subguard`.
3. Under **Code**, set **Source code** and **Working directory** to `/home/YOURNAME/SubGuard`.
4. Open the **WSGI configuration file** link, delete everything in it, and paste:

   ```python
   import sys

   path = "/home/YOURNAME/SubGuard"
   if path not in sys.path:
       sys.path.insert(0, path)

   from wsgi import app as application
   ```

5. Under **Static files**, add URL `/static/` with directory `/home/YOURNAME/SubGuard/app/static`.
6. Under **Security**, switch **Force HTTPS** on.
7. Select the green **Reload** button.

## 6. Check the site

Open `https://YOURNAME.pythonanywhere.com`, create an account and add a subscription.

If you see an error page, open the **Error log** link on the Web page. The last lines say what went wrong. The most common causes are a typo in the WSGI file path or a missing `SECRET_KEY`.

## 7. Switch on the daily reminders

The repository already contains the job: `.github/workflows/reminders.yml`. It runs once a day and asks your site to send any reminders that are due. It needs two secrets.

On GitHub, open the repository → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**, and add:

| Name | Value |
| --- | --- |
| `SUBGUARD_URL` | `https://YOURNAME.pythonanywhere.com` |
| `REMINDER_TRIGGER_TOKEN` | exactly the same value as in the server's `.env` |

Then open the **Actions** tab → **Daily reminders** → **Run workflow** to try it straight away. A green tick means the site answered. The log shows how many emails were sent, for example `{"failed":0,"sent":1}`.

Things to know:

- The job runs at about 06:17 UTC. GitHub can start scheduled jobs late when it is busy.
- Reminders go out once a day, not every 15 minutes as with `flask reminders` on your own computer.
- GitHub pauses scheduled jobs in a repository with no activity for 60 days, and emails you first. Selecting **Enable workflow** on the Actions tab turns it back on.
- Running the job twice in a day is safe. Each reminder is recorded and sent only once.

## 8. Portfolio address on Netlify (optional)

Netlify can show SubGuard at a `netlify.app` address while the app, its database and the reminders stay on PythonAnywhere. Netlify forwards every request to PythonAnywhere and passes the answer back, so visitors stay on the Netlify address the whole time.

The settings are in the `netlify` folder of this repository. Nothing in it is secret.

1. Sign up at https://app.netlify.com with **GitHub**.
2. Select **Add new project** → **Import an existing project** → **GitHub**, allow Netlify to see the `SubGuard` repository, and select it.
3. Set **Base directory** to `netlify`. Leave the build command empty. Select **Deploy**.
4. Rename the project: **Project configuration** → **Change project name**. The address becomes `https://NAME.netlify.app`.
5. On PythonAnywhere, add this line to `.env` (without `https://`), then select **Reload** on the Web page:

   ```
   PUBLIC_PROXY_HOST=NAME.netlify.app
   ```

   Without it, pages load through Netlify but every form (log in, save, log out) is refused.

Things to know:

- The daily reminder job keeps calling PythonAnywhere directly. Leave its `SUBGUARD_URL` secret as it is.
- Netlify's free plan has 300 credits a month. A deploy costs 15, and Netlify only deploys when the `netlify` folder changes. Ordinary visits cost very little. If the credits run out, the Netlify address shows "Site not available" until the next month, while the PythonAnywhere address keeps working.
- Netlify gives up on a request after 26 seconds.
- Through Netlify, every visitor appears to come from Netlify's servers, so the failed-login limit works per email address.

## Updating the site later

In a PythonAnywhere Bash console:

```bash
cd ~/SubGuard && workon subguard && git pull && pip install -r requirements.txt && flask init-db
```

Then select **Reload** on the Web page.

## Backing up your data

Everything is in one file: `/home/YOURNAME/SubGuard/instance/subguard.db`. Download a copy from the **Files** page from time to time.
