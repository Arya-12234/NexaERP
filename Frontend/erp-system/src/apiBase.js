const rawBaseUrl = process.env.REACT_APP_API_BASE_URL;

if (rawBaseUrl == null || String(rawBaseUrl).trim() === "") {
  throw new Error(
    "Missing REACT_APP_API_BASE_URL. Set it in Frontend/erp-system/.env.local."
  );
}

export const API_BASE_URL = String(rawBaseUrl).trim().replace(/\/+$/, "");
export const API_ROOT = `${API_BASE_URL}/api`;
