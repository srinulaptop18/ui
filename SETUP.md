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
* **Attempts**: every attempt of every student with filters (exam, student, flagged only). Open one for the question-wise result and the
  times of each tab switch. **Dismiss a flag** with a note (for example "phone call"), or delete the attempt.
* **Exams**: upload an exam .json and it appears for students at once (it is stored in the database, so no GitHub needed). **Hide or show**
  any exam without deleting it (a hidden exam cannot even be opened by typing its code). See which questions were hardest across all students.
  Exams that come from files in GitHub can be hidden here; delete the file in GitHub to remove one for good.
* **Settings**: how many tab switches flag an exam, whether the exam then submits automatically, whether new students can create accounts
  (turn it off once everyone has signed up), and an **announcement** shown on every student's home page. Downloads of all data. A danger zone
  to delete all attempts.
* **Activity log**: every change an admin makes, with the time.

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
