import axios from 'axios';
import { API_ROOT } from './apiBase';
import { attachAuth, saveAuthenticatedFile } from './erpAuth';

const api = axios.create({ baseURL: API_ROOT });
attachAuth(api);

// ── Finance ────────────────────────────────────────────────────
// Endpoints: /api/finance/
export const financeApi = {
  // Accounts
  getAccounts:        ()           => api.get('/finance/accounts/'),
  createAccount:      (data)       => api.post('/finance/accounts/', data),
  getAccount:         (id)         => api.get(`/finance/accounts/${id}/`),
  updateAccount:      (id, data)   => api.put(`/finance/accounts/${id}/`, data),
  deleteAccount:      (id)         => api.delete(`/finance/accounts/${id}/`),

  // Journal Entries
  getJournalEntries:  (params)     => api.get('/finance/journal-entries/', { params }),
  getJournalEntry:    (id)         => api.get(`/finance/journal-entries/${id}/`),
  createJournalEntry: (data)       => api.post('/finance/journal-entries/', data),
  postJournalEntry:   (id)         => api.post(`/finance/journal-entries/${id}/post/`),
  voidJournalEntry:   (id)         => api.post(`/finance/journal-entries/${id}/void/`),

  // Trial Balance
  getTrialBalance:    (params)     => api.get('/finance/trial-balance/', { params }),
};

// ── Payroll ────────────────────────────────────────────────────
// Endpoints: /api/payroll/
export const payrollApi = {
  // Departments
  getDepartments:     ()           => api.get('/payroll/departments/'),
  createDepartment:   (data)       => api.post('/payroll/departments/', data),
  getDepartment:      (id)         => api.get(`/payroll/departments/${id}/`),
  updateDepartment:   (id, data)   => api.put(`/payroll/departments/${id}/`, data),

  // Employees
  getEmployees:       (params)     => api.get('/payroll/employees/', { params }),
  getEmployee:        (id)         => api.get(`/payroll/employees/${id}/`),
  createEmployee:     (data)       => api.post('/payroll/employees/', data),
  updateEmployee:     (id, data)   => api.put(`/payroll/employees/${id}/`, data),
  terminateEmployee:  (id)         => api.delete(`/payroll/employees/${id}/`),

  // Payroll Runs
  getRuns:            (params)     => api.get('/payroll/runs/', { params }),
  getRun:             (id)         => api.get(`/payroll/runs/${id}/`),
  createRun:          (data)       => api.post('/payroll/runs/', data),
  getSummary:         (id)         => api.get(`/payroll/runs/${id}/summary/`),
  getPayslips:        (id)         => api.get(`/payroll/runs/${id}/payslips/`),
  getPayslip:         (id)         => api.get(`/payroll/payslips/${id}/`),

  // Workflow
  calculateRun:       (id)         => api.post(`/payroll/runs/${id}/calculate/`),
  submitRun:          (id)         => api.post(`/payroll/runs/${id}/submit/`),
  approveHR:          (id)         => api.post(`/payroll/runs/${id}/approve-hr/`),
  approveFinance:     (id)         => api.post(`/payroll/runs/${id}/approve-finance/`),
  rejectRun:          (id, reason) => api.post(`/payroll/runs/${id}/reject/`, { reason }),
  markPaid:           (id)         => api.post(`/payroll/runs/${id}/mark-paid/`),

  downloadPaymentFile: (id) => saveAuthenticatedFile(api, `/payroll/runs/${id}/payment-file/`, { fallbackName: `payment-file-${id}.csv` }),
  downloadP10:         (id) => saveAuthenticatedFile(api, `/payroll/runs/${id}/p10/`, { fallbackName: `p10-${id}.csv` }),
  downloadNssf:        (id) => saveAuthenticatedFile(api, `/payroll/runs/${id}/nssf/`, { fallbackName: `nssf-${id}.csv` }),
  downloadShif:        (id) => saveAuthenticatedFile(api, `/payroll/runs/${id}/shif/`, { fallbackName: `shif-${id}.csv` }),
  downloadHousingLevy: (id) => saveAuthenticatedFile(api, `/payroll/runs/${id}/housing-levy/`, { fallbackName: `housing-levy-${id}.csv` }),
};

// ── Fixed Assets ───────────────────────────────────────────────
// Endpoints: /api/assets/
export const assetsApi = {
  // Categories
  getCategories:      ()           => api.get('/assets/categories/'),
  createCategory:     (data)       => api.post('/assets/categories/', data),
  getCategory:        (id)         => api.get(`/assets/categories/${id}/`),
  updateCategory:     (id, data)   => api.put(`/assets/categories/${id}/`, data),

  // Assets
  getSummary:         ()           => api.get('/assets/summary/'),
  getAssets:          (params)     => api.get('/assets/', { params }),
  getAsset:           (id)         => api.get(`/assets/${id}/`),
  createAsset:        (data)       => api.post('/assets/', data),
  updateAsset:        (id, data)   => api.put(`/assets/${id}/`, data),

  // Depreciation
  depreciateOne:      (id)         => api.post(`/assets/${id}/depreciate/`),
  depreciateAll:      ()           => api.post('/assets/depreciate-all/'),
  getSchedule:        (id)         => api.get(`/assets/${id}/schedule/`),

  // Lifecycle
  dispose:            (id, data)   => api.post(`/assets/${id}/dispose/`, data),
  revalue:            (id, data)   => api.post(`/assets/${id}/revalue/`, data),

  // Maintenance
  getMaintenance:     (id)         => api.get(`/assets/${id}/maintenance/`),
  addMaintenance:     (id, data)   => api.post(`/assets/${id}/maintenance/`, data),
};

// ── Accounts Payable ───────────────────────────────────────────
// Endpoints: /api/ap/
export const apApi = {
  // Dashboard & Aging
  getDashboard:        ()           => api.get('/ap/dashboard/'),
  getAging:            ()           => api.get('/ap/aging/'),

  // Vendors
  getVendors:          (params)     => api.get('/ap/vendors/', { params }),
  getVendor:           (id)         => api.get(`/ap/vendors/${id}/`),
  createVendor:        (data)       => api.post('/ap/vendors/', data),
  updateVendor:        (id, data)   => api.put(`/ap/vendors/${id}/`, data),
  getVendorStatement:  (id)         => api.get(`/ap/vendors/${id}/statement/`),

  // Bills
  getBills:            (params)     => api.get('/ap/bills/', { params }),
  getBill:             (id)         => api.get(`/ap/bills/${id}/`),
  createBill:          (data)       => api.post('/ap/bills/', data),
  submitBill:          (id)         => api.post(`/ap/bills/${id}/submit/`),
  approveProcurement:  (id)         => api.post(`/ap/bills/${id}/approve-procurement/`),
  approveFinance:      (id)         => api.post(`/ap/bills/${id}/approve-finance/`),
  rejectBill:          (id, reason) => api.post(`/ap/bills/${id}/reject/`, { reason }),
  payBill:             (id, data)   => api.post(`/ap/bills/${id}/pay/`, data),

  // Payments
  getPayments:         (params)     => api.get('/ap/payments/', { params }),
};

// ── Accounts Receivable ────────────────────────────────────────
// Endpoints: /api/ar/
export const arApi = {
  // Dashboard & Aging
  getDashboard:         ()           => api.get('/ar/dashboard/'),
  getAging:             ()           => api.get('/ar/aging/'),

  // Customers
  getCustomers:         (params)     => api.get('/ar/customers/', { params }),
  getCustomer:          (id)         => api.get(`/ar/customers/${id}/`),
  createCustomer:       (data)       => api.post('/ar/customers/', data),
  updateCustomer:       (id, data)   => api.put(`/ar/customers/${id}/`, data),
  getCustomerStatement: (id)         => api.get(`/ar/customers/${id}/statement/`),

  // Invoices
  getInvoices:          (params)     => api.get('/ar/invoices/', { params }),
  getInvoice:           (id)         => api.get(`/ar/invoices/${id}/`),
  createInvoice:        (data)       => api.post('/ar/invoices/', data),
  approveInvoice:       (id)         => api.post(`/ar/invoices/${id}/approve/`),
  sendInvoice:          (id)         => api.post(`/ar/invoices/${id}/send/`),
  collectInvoice:       (id, data)   => api.post(`/ar/invoices/${id}/collect/`, data),
  cancelInvoice:        (id)         => api.post(`/ar/invoices/${id}/cancel/`),
  issueCreditNote:      (id, data)   => api.post(`/ar/invoices/${id}/credit-note/`, data),

  // Receipts
  getReceipts:          (params)     => api.get('/ar/receipts/', { params }),
};

// ── Subscription billing ───────────────────────────────────────
// Endpoints: /api/billing/  (NexaERP plans, not Finance invoices or AP payments)
export const billingApi = {
  startCheckout: (data) => api.post('/billing/checkout/', data),
  verifyCheckout: (reference) => api.post(`/billing/checkout/${encodeURIComponent(reference)}/verify/`),
  listReceipts: () => api.get('/billing/receipts/'),
  downloadReceipt: (number) => saveAuthenticatedFile(
    api,
    `/billing/receipts/${encodeURIComponent(number)}/pdf/`,
    { fallbackName: `${number}.pdf` },
  ),
};