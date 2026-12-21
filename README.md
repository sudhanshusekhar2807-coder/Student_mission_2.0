# Student Mission 2.0 Coaching Platform

Full-stack coaching website, **Admin Panel**, and **Student Portal** built with **FastAPI**, **Supabase (PostgreSQL + Storage)** or **SQLite**, and responsive **HTML5/CSS3/ES6 JavaScript**.

## Key Features
- **Public Coaching Website (`/`):**
  - Dynamic **Batches & Timings** (`Foundation`, `Entrance`, `Competitive`), filter tabs, and enquiry batch selector.
  - Solo Educator **Bio & Achievements** (`#teacher-bio`) with optional photo upload.
  - Admin-managed **Mentors**, **Track Record**, **Campus & Helpline Details**, and **WhatsApp** quick-contact.
  - Free Demo & Admission Enquiry form.
- **Admin Panel (`/admin`):**
  - **Batches & Timings:** Add, edit, show/hide, or delete batches, timings, modes, and highlights.
  - **Teacher Bio & Campus:** Edit solo educator bio, achievements, photo, campus address, timings, phone, email, and announcement ticker.
  - **Mentors & Track Record:** Add, edit, or delete mentor cards and student result/review cards.
  - **Groups & Students:** Create/edit batch groups and assign students to groups.
  - **Notices & Study Material:** Publish notices and upload study materials to **All Students** or **Specific Groups**.
  - **Timed Quizzes:** Configurable countdown limit, negative marking, interactive MCQ builder, and CSV bulk import.
  - **Paid Mock Tests & Payment Approvals:** Set test price (`₹`), upload per-test **Payment QR Code**, review UTR & payment screenshot proofs, and approve to grant **unlimited retakes**.
- **Student Portal (`/student`):**
  - View group-targeted notices and download protected study materials.
  - Take **Timed Quizzes** with live server-enforced countdown timer & auto-submit.
  - Pay via **Mock Test QR Code**, submit UTR + screenshot, and take **unlimited mock test attempts** once approved by Admin.

---

## Local Development Setup (Zero Cloud Setup Needed)
1. Install dependencies:
   ```powershell
   python -m pip install -r requirements-dev.txt
   ```
2. Start the server (automatically uses local `student_mission.db` and `uploads/`):
   ```powershell
   python -m uvicorn app.main:app --reload --port 8000
   ```
3. Open in your browser:
   - Public Website: `http://127.0.0.1:8000/`
   - Student Portal: `http://127.0.0.1:8000/student`
   - Admin Panel: `http://127.0.0.1:8000/admin`

*(Local dev default credentials: Admin `admin@studentmission.in` / `Admin@123`, Demo Student `student@studentmission.in` / `Student@123`. Disabled automatically when `SM_ENV=production`.)*

---

## Deploy Live on Vercel + Supabase (Recommended Free-Tier Cloud)

### Step 1: Create a Supabase Project
1. Sign in to [Supabase](https://supabase.com) and create a new project.
2. Copy your **Postgres Connection String** (*Project Settings → Database → Connection string → Transaction Pooler (port 6543)*).
3. Copy your **Project URL** and **Service Role Key** (*Project Settings → API*).

### Step 2: Import to Vercel
1. Go to [Vercel](https://vercel.com), click **Add New → Project**, and import `vishwajit-create/student-mission-2.0`.
2. Add these **Environment Variables** in Vercel Project Settings:
   - `SM_ENV` = `production`
   - `SM_COOKIE_SECURE` = `true`
   - `SM_SEED_DEMO_DATA` = `false`
   - `SM_SECRET_KEY` = *(any random 32+ character string)*
   - `SM_ADMIN_EMAIL` = *(your admin email)*
   - `SM_ADMIN_PASSWORD` = *(your strong admin password)*
   - `DATABASE_URL` = *(your Supabase Pooler Postgres URI)*
   - `SUPABASE_URL` = *(your Supabase Project URL)*
   - `SUPABASE_SERVICE_ROLE_KEY` = *(your Supabase `service_role` key)*
   - `SM_SUPABASE_BUCKET` = `student-mission`
3. Click **Deploy**. On the first request, the app automatically creates all PostgreSQL tables, creates the private Supabase Storage bucket, and seeds your Admin user and default batches.

> **Note on Vercel File Upload Limit:** Vercel serverless functions cap request payloads at 4.5 MB (enforced at 4 MB by default). For large study material PDFs (> 4 MB), paste a Google Drive / cloud share link in the **External Resource URL** field when publishing Study Material.

---

## Alternative Deployment: Render / Docker / VPS
This repo also includes [render.yaml](render.yaml), [Dockerfile](Dockerfile), and [Procfile](Procfile) if you prefer hosting with local SQLite + a `/data` persistent disk.

## Running Automated Tests
```powershell
python -m pytest -v
```
