# MeetCute — Offline Dating App (CSV-backed prototype)

This is a local-only, responsive web app prototype. A small Python runtime serves the UI and reads/writes CSV files automatically. It uses only Python's standard library; no internet connection or third-party Python packages are required.

## Requirements
- Python 3.10 or newer
- A modern browser

## Run on Windows
1. Extract the ZIP into a folder, for example `C:\MeetCute`.
2. Open that folder in File Explorer.
3. Double-click `run_windows.bat`.
4. If internet connection isn't there: Open browser, type `http://127.0.0.0:8000` & press enter.
5. If internet connection is there: Open browser, type `http://[IPv4 address]:8000` & press enter.
6. Keep the terminal window open while using the app. Close it with Ctrl+C when finished.

If double-clicking does not work, open Command Prompt in the folder and run:
`py -3 server.py`

## Run on macOS / Linux
Open a terminal in the extracted folder and run:
`python3 server.py`
Then open `http://127.0.0.1:8000`.

## Matching behavior (v16)
- Users with Auto-Swipe ON do not manually Like or Pass; Auto-Swipe is an automatic approval for compatible profiles.
- If both users have Auto-Swipe ON, both approvals can create a match automatically.
- If one user has Auto-Swipe ON and the other OFF, the manual user must Like to create a match.
- If both users have Auto-Swipe OFF, both must Like each other.
- A Pass starts `LEFT_SWIPE_COOLDOWN_HOURS`; while active, the pair is hidden from both Discover feeds. When it expires, the pair can appear again if compatible.
- A Pass clears stale positive approvals so an old Like cannot cause an automatic match after the Pass cooldown.
- Unmatching starts `UNMATCH_COOLDOWN_HOURS`, independent of Pass cooldowns. When it expires, prior matching approvals do not count; the pair follows the normal fresh-pair rules. Profile data and conversation history remain.
- Decimal cooldown values are supported, for example `0.5` hours = 30 minutes.

## Data files
CSV files are created automatically in `data/`:
- `users.csv` — usernames and salted PBKDF2 password hashes (not plaintext passwords)
- `profiles.csv` — profile fields
- `preferences.csv` — desired-match preferences
- `swipes.csv` — swipe history and cooldown timestamps
- `matches.csv` — active and ended matches
- `messages.csv` — conversation history retained when users unmatch; removed when either account is deleted
- `unmatched_chats.csv` — system events and read-only conversation access after an unmatch
- `settings.csv` — configurable cooldown values

Initial settings:
- `LEFT_SWIPE_COOLDOWN_HOURS = 24`
- `UNMATCH_COOLDOWN_HOURS = 48`

You can change the numeric values in `data/settings.csv` while the app is stopped. Keep the `key,value` header and existing setting keys.

## Messaging behavior (v8)
- Deleting an account removes the conversation and all messages between that account and every other user; no chat box or deletion notice remains for the other user.
- Unmatching preserves the conversation history and adds a system notice for both users. The person who was unmatched sees who unmatched them.
- After unmatching, the conversation is read-only. Sending messages is allowed again only after the pair matches again.

## Current prototype behavior
- Usernames are unique and case-sensitive.
- Passwords are hashed with PBKDF2-HMAC-SHA256 and salted.
- Age must be 18 or older.
- Gender options: Man, Woman, Other. Other requires a description.
- Height is entered/displayed in feet and inches.
- Blank location/religion/height preferences mean “any”.
- Location and religion matching is case-insensitive exact matching when specified.
- Candidates must satisfy both users' preferences.
- Manual users can pass or like candidates.
- Auto-Swipe automatically approves eligible mutually compatible candidates when the user discovers profiles.
- A match requires reciprocal approval.
- Left-swipe cooldown is 24 hours by default; unmatch cooldown is 48 hours by default.
- An unmatch ends the match but preserves that pair's conversation as read-only. After cooldown, the pair may become eligible for a new recommendation; sending is re-enabled only after they match again.
- Messaging is available only between active matches. Messages are limited to 2,000 characters.
- Account deletion requires the exact username and current password. It removes the account, profile, preferences, swipes, matches, messages and active sessions from the local CSV data.
- Sessions are held in memory and expire; restarting the runtime signs users out.

## Important limitations
- This is a development prototype, not a production-ready dating service.
- All users on this runtime share the same local CSV files; do not expose the runtime to the internet.
- There is no photo verification, photo upload, messaging, moderation or reporting yet.
- Do not use real sensitive data. Local CSVs are readable by anyone with access to this computer.
- CSV writes are protected by an in-process lock, but CSV is not a robust multi-user database. Avoid multiple server instances on the same data folder.
- No password recovery or email verification is implemented.
- The current login session is in memory, so closing/restarting the runtime logs everyone out.
- The app is designed so the frontend calls a small API; the storage layer can later be replaced with an online implementation.

## Online migration direction
When ready, replace the local API/data implementation with trusted server-side endpoints and a shared database. Keep the frontend API calls abstracted from the CSV storage. Do not simply expose these CSV files as public downloads.


### Account deletion notices in Messages
When a user deletes their account while actively matched with someone, the remaining user gets a read-only conversation entry and a system message such as “Alex has deleted their account.” The deleted user's old messages and account data are removed; only the minimal notice and archived-conversation pointer remain so the other person can see what happened.
