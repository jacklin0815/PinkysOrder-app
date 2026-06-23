## Vision
Set up a web app integrate customer-sales-designers for order communications and approvals.

## Route
`/Users/jacklin0815/Projects/Business Apps/PinkysOrder-app/`

### Deployed URL
**Production**: [https://pinkysorder.onrender.com](https://pinkysorder.onrender.com)

### How to start (local dev)
```bash
cd "/Users/jacklin0815/Projects/Business Apps/PinkysOrder-app" && python3 app.py
```
Then open `http://localhost:5051`
(Port 5051 to avoid conflict with GeneralOrder-app on 5050)

### Deployment
- **Platform**: Render (free tier)
- **Region**: Oregon
- **WSGI**: gunicorn with 2 workers, 120s timeout
- **Auto-deploy**: Enabled — pushes to `main` branch trigger automatic deploys
- **Repo**: [github.com/jacklin0815/PinkysOrder-app](https://github.com/jacklin0815/PinkysOrder-app) (public)
- **Render dashboard**: [dashboard.render.com/web/srv-d82odht0lvsc738lkurg](https://dashboard.render.com/web/srv-d82odht0lvsc738lkurg)

### Tech Stack
- **Backend**: Flask (Python) on port 5000
- **Database**: SQLite (`orders.db`)
- **Translation**: Azure Translator free tier by default, with optional no-key Google Translate fallback (`TRANSLATION_FALLBACK_PROVIDER=google_free`)
- **Frontend**: Vanilla HTML/CSS/JS with 3-column layout
- **File storage**: Local filesystem under `uploads/customer/` and `uploads/drawings/`

### File Structure
```
order-app/
├── app.py              # Flask routes and workflow logic
├── db.py               # SQLite schema, CRUD helpers
├── translate.py        # Azure Translator + optional Google free fallback integration
├── fetch_orders.py     # Automated daily import from customer portal
├── templates/
│   ├── login.html      # Login page
│   ├── dashboard.html  # Task dashboard (4-column: Pending / Customer Approval / Approved / Production)
│   ├── index.html      # Order work page (3-column layout)
│   └── instructions.html # Role-based workflow instructions
├── static/
│   └── style.css       # Styling
└── uploads/
    ├── customer/       # Customer images/files
    └── drawings/       # Designer drawings
```

## Roles
- Admin — manages user accounts, can assign sales/designer roles
- Sales — approves translations, reviews and approves/returns drawings
- Designer — uploads drawings for review
Each user logs in with their own username/password. Role is fixed per account.

### Default Admin Account
- Username: `admin`
- Password: `admin123`

### Admin Capabilities
- Create new user accounts (customer, sales, designer)
- Delete non-admin users
- Change user roles
- Passwords are hashed — admin can create users but cannot view existing passwords
- **Sales → Designers Assignment** — designate a default designer for each sales person (optional). When that sales approves a translation, the designer is auto-selected.
- **Customer → Sales Assignment** — designate a default sales person for each customer (optional).
- **Delete PO** — admin can delete any order with a two-click confirmation (click ×, then "Sure?" within 3 seconds). Deletes the order and all associated files/comments.

## Steps

### 0. Login
- User visits `/` → redirected to `/login`
- Enter username and password, click "Login"
- After login, redirected to **Dashboard** showing pending and approved tasks
- Role is fixed per account (no role switching)

### 0.5 Dashboard
- **4-column layout**: Pending | ★ Pending Customer Approval | Approved | In Production
- Each column shows PO number, creation date, and status badge
- **Instructions button** in the top bar — opens a role-specific workflow guide at `/instructions`
- **Sales**: sees orders from designated links / assigned to them
- **Designer**: sees orders assigned to them
- **Admin**: sees all orders + "Manage Users" panel (user CRUD, Sales→Designer assignments, Customer→Sales assignments)
- Click any pending task card to open the work page (`/work/<id>`)
- Approved / Production tasks show expandable drawing download links

### 1. Data fetching
#### Time and frequency:
Everyday 8:00 am
#### Steps
- Access [Customer's website](https://pinkysorders.com/purchaseorders/cad-requests.php)
- Login credentials loaded from `PINKYS_USERNAME` and `PINKYS_PASSWORD` environment variables (no longer hardcoded)
- Access links in the column `CAD Req. #` which ever rows showing the status shows `*️⃣ Incomplete` or  `❌️ Needs Revisions`. 
- Fetch the texts and files that have been updated within 24 hours
- Input the text data fetched from the last step on the left panel and upload images/files downloaded from the last step
- **Assign to Sales1** Sales1 is created default in the system
- Automated "Submit & Translate"

### 2. Translation
- Azure Translator is the default free-tier provider (`TRANSLATION_PROVIDER=azure`)
- Optional no-key Google Translate fallback can be enabled with `TRANSLATION_FALLBACK_PROVIDER=google_free`
- Azure settings are loaded from `AZURE_TRANSLATOR_KEY` and `AZURE_TRANSLATOR_REGION`
- Text is auto-translated to Simplified Chinese
- If all translation providers fail, a visible manual-translation placeholder is saved so Sales can continue the workflow
- Translation appears in the center panel

### 3. Sales approve translation
- Sales opens the order from their dashboard
- Revise translation in the center panel (editable textarea)
- **Assign to Designer** via dropdown (picks from all designer users)
- Click "Approve Translation" to confirm

### 4. Translation shown to designer
- Once approved, the translation is visible to the Designer role
- Designer sees the order in their dashboard

### 5. Designer upload drawings
- Designer opens the order from their dashboard
- Use upload button in the right panel to upload drawings
- All file formats supported. Max file size: 10 MB.
- Designer can delete uploaded drawings with the × button
- Click "Submit Drawings for Review" to advance to Sales review

### 6. Sales approve or return drawings
- Sales opens the order from their dashboard
- **Approve Drawings** — advances to Customer review SECTION. **Add this new section for pending customer's approval.**
- **Return to Designer** — status goes back to Designer work; optional comments added
### 7. Pending customer's approval
- **Approve** — Sales to click approved drawings in the `pending customer's approval` section. Approval drawings come with a special icon and color.
- **Return to Sales** — order goes back to step 3 (sales_review_translation); optional comments added

### 8. Loop
- If customer returns at step 7, the order loops back to step 3 where Sales can review and approve the translation, re-triggering the designer-workflow loop until drawings are approved.

### 9. Download approved documents
- On approved orders, download links for all drawings appear in the right panel
- Anyone with access can view and download approved documents from the work page

## Workflow States
```
customer_input → translation_pending → sales_review_translation
                                           ├─ approve → designer_work
                                           └─ revise  → stays for re-review

designer_work → upload ⇄ delete → submit → sales_review_drawings
                            ├─ approve → customer_review
                            └─ return  → designer_work (with comments)

customer_review →
    ├─ approve → approved (done)
    └─ return  → sales_review_translation (with comments, loop to step 3)

approved → production (final stage, documents downloadable)
```

## Data Model

**users**: id, username, password (hashed with werkzeug.security using pbkdf2:sha256 — scrypt unavailable on macOS LibreSSL), role (admin/customer/sales/designer), default_sales_id, default_designer_id, created_at
**orders**: id, status, original_text, translated_text, sales_revised_text, customer_id, assigned_sales_id, assigned_designer_id, created_at
**files**: id, order_id, file_type (customer/drawing), filename, stored_path, uploaded_at
**comments**: id, order_id, step, role (sales/customer/designer), comment_text, created_at

## API Routes
| Method   | Route                                  | Action                                                 |
| -------- | -------------------------------------- | ------------------------------------------------------ |
| GET/POST | `/login`                               | Login page / authenticate                              |
| GET      | `/logout`                              | Logout (clears session)                                |
| GET      | `/`                                    | Redirect to /dashboard                                 |
| GET      | `/dashboard`                           | Task dashboard (4-column with PO dates)                |
| GET      | `/instructions`                        | Role-specific workflow instruction page                |
| GET      | `/work/new`                            | New order form (customer only)                         |
| GET      | `/work/<id>`                           | Work page for specific order                           |
| POST     | `/api/orders`                          | Create order + auto-translate                          |
| GET      | `/api/orders/<id>`                     | Get order details, files, comments                     |
| POST     | `/api/orders/<id>/assign-sales`        | Assign sales person to order                           |
| POST     | `/api/orders/<id>/assign-designer`     | Assign designer to order                               |
| POST     | `/api/orders/<id>/approve-translation` | Sales approves/revises translation (+ assign designer) |
| POST     | `/api/orders/<id>/upload-drawing`      | Designer uploads drawings                              |
| POST     | `/api/orders/<id>/submit-drawings`     | Designer submits drawings for review                   |
| POST     | `/api/orders/<id>/approve-drawing`     | Sales approves drawings                                |
| POST     | `/api/orders/<id>/return-drawing`      | Sales returns to designer                              |
| POST     | `/api/orders/<id>/customer-approve`    | Customer approves (done)                               |
| DELETE   | `/api/files/<id>`                      | Delete a file (designer only)                          |
| POST     | `/api/orders/<id>/customer-return`     | Customer returns to sales                              |
| POST     | `/api/orders/<id>/move-to-production`  | Move approved order to production                      |
| POST     | `/api/orders/move-to-production`       | Batch move approved orders to production               |
| POST     | `/api/orders/<id>/update-text`         | Customer updates text + re-translate                   |
| GET      | `/api/users`                           | Admin: list users                                      |
| POST     | `/api/users`                           | Admin: create user                                     |
| DELETE   | `/api/users/<id>`                      | Admin: delete user                                     |
| POST     | `/api/users/<id>/role`                 | Admin: update user role                                |
| POST     | `/api/customers/<id>/assign-sales`     | Admin: set customer's default sales                    |
| POST     | `/api/sales/<id>/assign-designer`      | Admin: set sales person's default designer             |
| DELETE   | `/api/orders/<id>`                     | Admin: delete order and all associated files/comments  |

---

## Automated Data Fetching

`fetch_orders.py` — scheduled daily at 8:00 AM via cron:

```bash
0 8 * * * cd "/Users/jacklin0815/Projects/Business Apps/PinkysOrder-app" && python3 fetch_orders.py
```

- Logs into pinkysorders.com with credentials from `PINKYS_USERNAME` / `PINKYS_PASSWORD` env vars
- Finds rows with "Incomplete" or "Needs Revisions" status
- Fetches text and files updated within 24 hours
- Creates orders auto-assigned to Sales1, auto-translated through the configured free translation providers
- Deduplicates by original text to avoid re-importing

## Instructions System

Each role has a dedicated instruction page at `/instructions` accessible from the "Instructions" button in the top bar. Content covers the complete workflow for admin, sales, designer, and customer roles with numbered step cards.

## PO Dates

Every order shows its creation date (`YYYY-MM-DD`) on the dashboard next to the PO number and on the work page status bar.

---

## To Do (do on your own)

### Security
- [x] **Remove DeepSeek translation supply** — translation now uses Azure Translator free tier by default, with optional `google_free` fallback
- [x] **Change Flask secret key** — `SECRET_KEY` env var auto-generated on Render
- [x] **Requirements fix** — added `requests>=2.31` to requirements.txt (needed by translate.py)
- [x] **Upgrade password hashing** — now using `werkzeug.security` with `pbkdf2:sha256` (scrypt unavailable on macOS LibreSSL); legacy plaintext auto-upgraded on login
- [x] **Add HTTPS** — Render provides HTTPS by default
- [x] **Rate limiting** — in-memory rate limiter on `/login` (5 attempts per IP per 5 min window)
- [x] **CSRF protection** — session-based CSRF token on all POST/PUT/DELETE routes; AJAX calls auto-inject token via fetch override
- [x] **Auth on all API routes** — `@login_required` added to 11 previously unprotected routes
- [x] **File upload validation** — `allowed_file()` now checks against a whitelist of 16 safe extensions
- [x] **Password display removed** — admin panel no longer shows plaintext passwords (hashed)
- [x] **Hardcoded credentials removed** — `fetch_orders.py` now uses `PINKYS_USERNAME` / `PINKYS_PASSWORD` env vars

### Production
- [x] **Use a WSGI server** — gunicorn on Render with 2 workers
- [x] **Deploy on Render** — [https://pinkysorder.onrender.com](https://pinkysorder.onrender.com)
- [ ] **Database backup** — `orders.db` is one file, but should be backed up regularly (cron job to copy)
- [ ] **Session timeout** — Flask sessions currently never expire; add `PERMANENT_SESSION_LIFETIME`

### Features
- [ ] **User self-service password change** — users can't change their own password yet
- [ ] **Notifications** — no email/webhook when an order gets assigned to you
- [ ] **Order numbering** — switch from auto-increment IDs to business format (e.g. `ORD-2026-001`)
- [ ] **Activity log** — track who did what and when (audit trail)
- [ ] **File size / count limits** — add per-order upload quotas
- [ ] **Mobile responsive layout** — 3-column grid breaks on small screens; add media queries

### Admin
- [x] **Customer → Sales assignment** — admin can designate default sales per customer on dashboard
- [x] **Delete PO** — admin can delete orders with two-click confirmation
- [ ] **Bulk user import** — CSV upload for creating many users at once
- [ ] **Reset user password** — admin can't reset passwords from the panel currently
