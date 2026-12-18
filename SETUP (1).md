# Keeping student accounts and scores permanently

By default the app saves results in a file (`history.db`) on the server. On Streamlit Cloud that file is erased
whenever the app restarts. To keep every student's account and scores for good, connect a free online database.
This takes about 10 minutes and you only do it once.

## 1. Create the database (Supabase, free)
1. Go to supabase.com, sign in, click **New project**. Pick any name and a **database password**. Write the password down.
2. When the project is ready, open **Project Settings > Database > Connection string**.
3. Choose **Session pooler** and copy the string. It looks like
   `postgresql://postgres.abcdefgh:[YOUR-PASSWORD]@aws-0-ap-south-1.pooler.supabase.com:5432/postgres`
4. Replace `[YOUR-PASSWORD]` with your password. If the password has symbols, write them as codes:
   `@` becomes `%40`, `#` becomes `%23`, `/` becomes `%2F`, `:` becomes `%3A`. (Letters and numbers need nothing.)

(Neon, at neon.tech, works the same way: create a project and copy its connection string.)

## 2. Give the app its secrets (never put these in GitHub)
On share.streamlit.io open your app, then **Settings > Secrets**, paste these two lines with your own values, and save:

    DATABASE_URL = "postgresql://postgres.abcdefgh:YourPassword@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    ADMIN_PASSWORD = "a-long-password-only-you-know"

`ADMIN_PASSWORD` switches on the admin dashboard (see below). Leave it out and there is no admin area at all.

The app restarts, creates its tables by itself, and from then on nothing is lost on restarts.
(`secrets.example.toml` shows the same line.)

## 3. Files to upload to GitHub
`app.py`, `store.py`, `admin.py`, `style.css`, `requirements.txt`, plus your exam `.json` files and train images as before.
`reset_pin.py` is only for you and is optional. **All of these are needed together**: the app will not start without `store.py` and `admin.py`,
and without `style.css` it runs but loses its design.

## How accounts work
* A student creates an account with a name and a PIN of 4 to 8 digits. Names are unique. PINs are stored scrambled (hashed), never as typed.
* After 5 wrong PINs the account is locked for 5 minutes.
* A student stays signed in for 12 hours, and a page refresh keeps them signed in and keeps an unfinished test.
  The sign-in lives in the page address (`?sid=...`), so **do not share a screenshot or link that shows the address**.
* Each student sees only their own scores, history and unfinished test.

## The admin dashboard
On the sign-in page, open **🛠 Admin sign-in**, enter your `ADMIN_PASSWORD`, and you get the dashboard instead of the student pages.
It is a separate sign-in: no student account can ever become an admin. 8 wrong passwords lock the admin sign-in for 5 minutes, and the
session ends after 2 hours without activity. Press **Sign out** when you are done.

* **Overview**: students, tests taken, average score, flagged attempts, tests per day, score spread, most-attempted exams.
* **Students**: search, open any student, see their attempts and weakest topics. **Reset a forgotten PIN**, unlock a locked account,
  delete their attempts, or delete the account. Download the list as CSV.
  **➕ Add many students at once**: type or upload one name per line (add `, PIN` after a name to choose its PIN, otherwise a 6-digit PIN is generated).
  You get a list of the new PINs to download and hand out. PINs are shown only once, because they are stored scrambled.
* **Attempts**: every attempt of every student with filters (exam, student, flagged only). Open one for the question-wise result and the
  times of each tab switch. **Dismiss a flag** with a note (for example "phone call"), or delete the attempt.
* **Exams**: upload an exam .json and it appears for students at once (it is stored in the database, so no GitHub needed). **Hide or show**
  any exam without deleting it (a hidden exam cannot even be opened by typing its code).
  **🗓 Schedule, attempts and answers** for each exam: an opening time and a closing time (the closing time is the last moment to START, and someone already
  taking the exam finishes normally), how many attempts each student may take (0 = unlimited; delete an attempt in the Attempts tab to give one more try),
  and when students may see the correct answers and explanations: always, only after the exam closes, or never. While answers are held back, the review,
  the CSV and PDF downloads, the Report button and practice questions from that exam all stay locked, so nothing leaks. See which questions were hardest across all students.
  Exams that come from files in GitHub can be hidden here; delete the file in GitHub to remove one for good.
* **Reports**: when a student spots a wrong answer key or a typo, they tap **🚩 Report a problem** under that question on their result page.
  Reports of the same question are grouped. Open one to see the question, the key, and what each student said. If the exam is in the database you can
  **edit the question right there** (text, options, correct answer, explanation). Reports are then marked fixed. New attempts use the corrected
  question; past scores are not re-graded. You can also mark a report fixed, dismiss it, or delete it.
* **Settings**: how many tab switches flag an exam, whether the exam then submits automatically, whether new students can create accounts
  (turn it off once everyone has signed up), the **time zone** used for opening and closing times (default Asia/Kolkata), and an **announcement** shown on every student's home page. Downloads of all data. A danger zone
  to delete all attempts.
* **Activity log**: every change an admin makes, with the time.

At the top of **Settings** is a **🩺 System check** for your live app. Open it after each deployment. It tells you plainly if results would be erased on a restart
(no database connected), if exam files with answers are still in GitHub, if an old `history.db` is lying in the repo, or if your admin password is short.

## Backups (do this even with the database)
In **Settings > 💾 Backup and restore** press **Prepare a full backup** and download the file. It holds every account (PINs stay scrambled),
result, exam you added in the dashboard, rule, report and setting. Keep it private. Download one after each test day.
If an app ever loses its data (for example a new app without a database), sign in as admin and **restore** the file: students sign in with their
old PINs and their results are back. A restore only works into an **empty** database, so it can never overwrite anything. It is also how you
move from the local file to the hosted database: connect the database first, then restore.

**Why did the accounts disappear when the app slept?** An app with no `DATABASE_URL` keeps everything in a file on Streamlit's free server,
and Streamlit wipes that file when the app sleeps or restarts. The app now shows a warning to everyone, and a red banner to you, whenever it
runs on a public address without a database. Data lost before the database was connected cannot be recovered.

## If students see "The database is not answering right now"
Free Supabase projects **pause after about a week without use**. Open your Supabase dashboard, press **Restore project**, wait a minute, then press
**Try again** on the app. Nothing is lost when a project pauses. If it keeps failing, check the `DATABASE_URL` secret (a wrong password or a copied
string with `[YOUR-PASSWORD]` still in it is the usual cause). Streamlit's free hosting also puts the app to sleep when nobody visits: just open the link and wait a few seconds.

### Keep the answers out of GitHub
Exam `.json` files in a public GitHub repo can be read by anyone, answers included. To fix that:
1. In the dashboard open **Exams** and press **Move all file exams to the database** (or move one at a time). Each exam can also be downloaded as a JSON backup.
2. Delete those `.json` files from GitHub. From now on add new exams with the dashboard's **Add an exam** upload, not through GitHub.
3. Know this: a file deleted from a public repo still shows in the repo's history. For real protection make the repo **private** (GitHub: Settings > Danger zone > Change visibility). Streamlit Cloud still deploys private repos.

Exams stored in the database survive restarts only if you connected the hosted database (step 1 and 2 above).

Students can still start an exam file they upload from their own computer, but only you can add exams for everyone.

## A student forgot their PIN
Open the student in the admin dashboard and set a new PIN. (Or, from your own computer, in the app folder:)

    python reset_pin.py "Ravi Kumar" 4821

For the online database run it with the same connection string first:
Windows PowerShell `$env:DATABASE_URL = "postgresql://..."`, Mac or Linux `export DATABASE_URL="postgresql://..."`.
(You need `pip install -r requirements.txt` once.) The lock is cleared too.

## If you already used the old version
Attempts saved before accounts existed stay in the old `history.db`. When a student creates an account with the **same name** they used
before, those old attempts move into their account (local `history.db` only).
