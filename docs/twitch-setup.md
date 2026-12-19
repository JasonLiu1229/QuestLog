# Getting your Twitch keys for IGDB

QuestLog gets its game data from [IGDB](https://www.igdb.com), which uses Twitch accounts
for API access. You need a free **Client ID** and **Client Secret**. This takes about
5 minutes, and you don't install anything.

## Part 1: Twitch account with two-factor authentication

1. Go to **twitch.tv** and click **Sign Up** in the top right. If you already have a
   Twitch account, log in and skip to step 3.
2. Fill in a username, password and birthday, then confirm the code Twitch emails you.
   Twitch may ask you to verify your email before you can turn on two-factor authentication.
3. Click your **profile picture** in the top right, then **Settings**.
4. Open the **Security and Privacy** tab.
5. Under **Security**, click **Set Up Two-Factor Authentication**.
6. Enter your phone number and the code Twitch texts you. You can also link an
   authenticator app (Google Authenticator, Microsoft Authenticator, Authy) by scanning
   the QR code.
7. When it says two-factor authentication is on, you're done with this part.

## Part 2: Register an app in the developer console

1. Go to **https://dev.twitch.tv/console** and click **Log in with Twitch**.
   Approve the login (and the 2FA code if it asks).
2. Click **Applications** in the menu, then **+ Register Your Application**.
3. Fill in the form:
   - **Name:** something unique, for example `questlog-yourname-mcp`. Names must be unique
     across all of Twitch and can't contain the word "Twitch". If it's taken, add some numbers.
   - **OAuth Redirect URLs:** `http://localhost`, then click **Add**.
   - **Category:** `Application Integration`.
   - **Client Type:** `Confidential`.
4. Tick the "I'm not a robot" check if it shows one, then click **Create**.

## Part 3: Copy the Client ID and Secret

1. On the Applications list, click **Manage** next to your new app.
2. Near the bottom you'll see **Client ID**. Copy it, for example into Notepad for now.
3. Under it, click **New Secret** and confirm. The **Client Secret** appears.
   - **Copy it right away.** Twitch only shows it once. If you lose it, click **New Secret**
     again. That makes the old secret stop working, which is fine.
4. Don't paste the secret into a chat, an issue or anywhere public. It goes only into the
   setup command below.

## Part 4: Store them in QuestLog

In PowerShell, in the project folder:

```powershell
uv sync
uv run questlog-mcp setup
```

1. Paste the **Client ID** when it asks and press Enter.
2. Paste the **Client Secret** and press Enter. Nothing appears while you type or paste;
   that's on purpose.
3. It tests both with Twitch and IGDB. You should see:
   ```
   Works (IGDB answered with '...').
   Saved to the OS keyring (Windows), service name 'questlog-mcp'.
   ```
4. Delete the Notepad copy you made, so the secret only lives in Windows Credential Manager.

Then confirm everything works:

```powershell
uv run questlog-mcp check
```

If Claude Desktop was already running, fully quit it (tray icon → Quit) and open it again
so the server picks up the keys.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Twitch rejected the Client ID or Client Secret" | You probably copied an extra space or an old secret. Click **New Secret** again and rerun `setup`. |
| The Register button is greyed out or gives an error | Two-factor authentication isn't on yet. Go back to Part 1. |
| Right-click paste doesn't work in the hidden prompt | Use Ctrl+V, or right-click once, then press Enter. |
| You want to see or remove what's stored | `uv run questlog-mcp setup --show` or `uv run questlog-mcp setup --reset` |
| You'd rather not use the keyring | Put `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` in `.env` (copy `.env.example`). The keyring wins if both are set. |

## Lost or leaked secret?

Open your app at https://dev.twitch.tv/console/apps, click **Manage**, then **New Secret**.
The old secret stops working at once. Run `uv run questlog-mcp setup` again with the new one.
