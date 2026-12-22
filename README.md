# NexaERP – Enterprise Resource Planning System

**NexaERP** is a modern, full-stack Enterprise Resource Planning (ERP) system designed to help businesses manage and streamline their daily operations from one centralized platform.

The platform brings together essential business functions, including finance, human resources, payroll, inventory, purchasing, orders, reporting, and user administration.

Built with **Django, Python, React, and PostgreSQL**, NexaERP aims to simplify business processes, improve operational efficiency, and provide organizations with better visibility and control over their operations.

---

## Overview

Managing different business operations using separate systems can lead to fragmented information, inefficient workflows, and difficulties tracking organizational performance.

NexaERP addresses this challenge by providing an integrated platform where businesses can manage their core operations through a centralized system.

The application features a modern user interface, secure authentication, role-based access control, and dedicated modules for different business functions.

## Key Features

- **Centralized Business Management:** Manage multiple business functions from one platform.
- **Secure Authentication:** Firebase-powered authentication with email verification.
- **Role-Based Access Control:** Assign users roles and permissions according to their responsibilities.
- **Financial Management:** Manage accounting operations and general ledger activities.
- **Human Resource Management:** Organize employee and HR operations.
- **Inventory Management:** Manage products, categories, and inventory operations.
- **Payroll Management:** Support payroll and related financial workflows.
- **Business Reporting:** Access business information and operational reports.
- **Subscription Management:** Support subscription plans and payment checkout integration.
- **Responsive User Interface:** Navigate business operations through a modern application interface.

---

## Application Modules

NexaERP is organized into nine major modules.

| Module | Description |
|---|---|
| Finance & General Ledger | Supports financial records, chart of accounts, and journal entries. |
| HR & Payroll | Manages human resource and payroll operations. |
| Inventory | Handles inventory records, products, and stock-related operations. |
| Orders | Supports business order management. |
| Purchase | Manages purchasing operations and related records. |
| Reporting | Provides access to business reports and operational information. |
| Fixed Assets | Supports fixed asset management. |
| Support | Provides system support and health monitoring. |
| Settings & Users | Manages users, roles, permissions, and system settings. |

---

## Technology Stack

NexaERP uses a modern full-stack architecture.

### Backend
- Python
- Django
- Django REST Framework
- PostgreSQL

### Frontend
- React
- TypeScript
- Vite
- JavaScript
- CSS

### Authentication & Integrations
- Firebase Authentication
- Paystack payment integration

### Development Tools
- Git
- GitHub
- npm
- Visual Studio Code

---

## System Architecture

NexaERP follows a client-server architecture.

```text
             USER
               |
               v
       REACT FRONTEND
        (Vite / UI)
               |
               v
         REST API
               |
               v
       DJANGO BACKEND
       (Business Logic)
               |
               v
          POSTGRESQL
          (Database)

       External Services
        /           \
    Firebase      Paystack
 Authentication   Payments
```

The frontend communicates with the Django backend through API endpoints. The backend handles business logic, authentication-related workflows, data processing, and database operations.

---

## Project Structure

The repository is organized into separate backend and frontend applications.

```text
NexaERP/
│
├── My_ERP/
│   ├── apps/
│   │   ├── Finance/
│   │   ├── HR/
│   │   ├── Inventory/
│   │   ├── Orders/
│   │   ├── Purchase/
│   │   ├── Reporting/
│   │   ├── FixedAssets/
│   │   ├── Support/
│   │   └── Users/
│   │
│   ├── manage.py
│   └── requirements.txt
│
├── Frontend/
│   └── erp-system/
│       ├── src/
│       ├── public/
│       ├── package.json
│       └── vite.config.js
│
└── README.md
```

*Note: The directory tree illustrates the main application organization. Individual filenames and module directory names should be checked against the current repository.*

---

## Getting Started

Follow these instructions to set up NexaERP on your local machine.

### Prerequisites

Install the following software:

- Python 3.12
- Node.js and npm
- PostgreSQL
- Git

### 1. Clone the Repository

```bash
git clone https://github.com/Arya-12234/NexaERP.git

cd NexaERP
```

### 2. Backend Setup

Navigate to the Django backend:

```bash
cd My_ERP
```

Create a Python virtual environment:

```bash
python -m venv venv
```

Activate the environment on Windows:

```powershell
.\venv\Scripts\Activate.ps1
```

Install the backend dependencies:

```bash
pip install -r requirements.txt
```

Configure your backend environment variables and PostgreSQL database credentials in your local `.env` file.

Run database migrations:

```bash
python manage.py migrate
```

Create an administrator account if required:

```bash
python manage.py createsuperuser
```

Start the Django development server:

```bash
python manage.py runserver
```

The backend will be available at:

`http://127.0.0.1:8000/`

### 3. Frontend Setup

Open a separate terminal and navigate to the frontend:

```bash
cd Frontend/erp-system
```

Install dependencies:

```bash
npm install
```

Configure the frontend environment with the backend API URL and the required Firebase configuration.

Start the development server:

```bash
npm run dev
```

The frontend will be available at:

`http://localhost:3000/`

*The frontend development port is subject to the Vite configuration.*

---

## Environment Configuration

NexaERP requires environment configuration for its backend, frontend, database, and external integrations.

Configure the following:

**Backend**
- Django secret key
- Database name
- Database username
- Database password
- Database host and port
- Firebase Admin SDK service account credentials
- Paystack secret key and callback configuration

**Frontend**
- Backend API base URL
- Firebase project configuration

Keep all credentials and secret keys in local environment files.

**Important:** Never commit `.env` files, Firebase service account keys, database passwords, or payment secret keys to GitHub.

---

## Security and Access Management

NexaERP incorporates security and access management features designed to protect business information.

These include:

- Firebase email verification.
- User onboarding and account approval workflows.
- Role-based access control.
- Granular user permissions.
- Protected application functionality.
- Business administrator access management.

Users receive access according to their assigned roles and permissions.

---

## Payments and Subscriptions

NexaERP includes subscription management and Paystack payment checkout integration.

The platform supports subscription plans designed for different business requirements.

| Plan | Monthly Price |
|---|---:|
| Starter | KES 8,500 |
| Professional | KES 18,500 |

Payment processing and subscription verification are handled through the payment integration.

---

## Development and Testing

NexaERP uses automated tests to help maintain application reliability.

Backend tests can be executed using:

```bash
python manage.py test
```

Frontend tests can be executed using:

```bash
npm test
```

Refer to the individual application configurations for additional test commands.

---

## Contributing

Contributions and suggestions are welcome.

If you would like to contribute:

1. Fork the repository.
2. Create a feature branch.
3. Make your changes.
4. Run relevant tests.
5. Commit your changes.
6. Open a pull request describing your contribution.

For major changes, consider opening an issue first to discuss the proposed improvement.

---

## Project Goals

NexaERP aims to provide businesses with an integrated management platform that:

- Reduces fragmented business processes.
- Improves operational visibility.
- Simplifies financial and administrative management.
- Strengthens accountability through user permissions.
- Supports more efficient business decision-making.
- Provides a foundation for scalable business operations.

---

## Project Information

**Project Name:** NexaERP  
**Category:** Enterprise Resource Planning (ERP)  
**Architecture:** Full-stack client-server application  
**Backend:** Python / Django  
**Frontend:** React / Vite  
**Database:** PostgreSQL  
**Repository:** https://github.com/Arya-12234/NexaERP

---

## License

Please refer to the repository's license file for applicable usage and distribution terms.
