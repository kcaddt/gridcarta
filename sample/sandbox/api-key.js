/**
 * GridCarta Developer API Key Request Form — Pure Vanilla ES Module.
 *
 * Security & architecture invariants:
 * - Zero unsafe DOM sinks (strictly textContent and form control properties).
 * - Strict allow-list parsing for URL query parameters (?scope, ?interface, ?from).
 * - Cookieless, zero persistent browser storage, honeypot spam guard.
 * - Paste the public Web3Forms access key into WEB3FORMS_ACCESS_KEY once provisioned.
 */

const CONTACT_EMAIL = "contact@gridcarta.com";
const WEB3FORMS_ENDPOINT = "https://api.web3forms.com/submit";
// Public client-side Web3Forms form routing UUID (domain-restricted to gridcarta.com).
const WEB3FORMS_ACCESS_KEY = "bf10f954-7657-44e1-a408-2a5172e2d237";

const ALLOWED_INTERFACES = new Map([
  ["rest", "REST JSON API"],
  ["python", "Python SDK"],
  ["mcp", "MCP Server"],
  ["parquet", "Parquet / Bulk CSV"],
]);

const ALLOWED_SCOPES = new Map([
  ["freemium", "Freemium tier (250 req/mo · 200-site sample · 90d spreads)"],
  ["full", "Full access evaluation (100% FR+DE · daily diffs · 5y spreads)"],
]);

const ALLOWED_SOURCES = new Set([
  "home-access",
  "home-uc3",
  "home-preview",
  "home-contact",
  "api",
  "mcp",
]);

function applyAllowlistedQueryDefaults(form) {
  const params = new URLSearchParams(window.location.search);

  const scopeParam = (params.get("scope") || "").trim().toLowerCase();
  const mappedScope = ALLOWED_SCOPES.get(scopeParam);
  const scopeSelect = form.querySelector("#dev-scope");
  if (mappedScope && scopeSelect) {
    scopeSelect.value = mappedScope;
  }

  const ifaceParam = (params.get("interface") || "").trim().toLowerCase();
  const mappedInterface = ALLOWED_INTERFACES.get(ifaceParam);
  if (mappedInterface) {
    form.querySelectorAll('input[name="interfaces"]').forEach((box) => {
      if (box.value === mappedInterface) {
        box.checked = true;
      }
    });
  }

  const fromParam = (params.get("from") || "").trim().toLowerCase();
  return ALLOWED_SOURCES.has(fromParam) ? fromParam : "direct";
}

function initApiKeyForm() {
  const form = document.getElementById("api-key-form");
  const feedback = document.getElementById("api-key-feedback");
  const submitBtn = document.getElementById("api-key-submit-btn");
  if (!form || !feedback || !submitBtn) {
    return;
  }

  const referralSource = applyAllowlistedQueryDefaults(form);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    feedback.classList.remove("is-error");

    const formData = new FormData(form);
    if (formData.get("botcheck")) {
      return;
    }

    const name = String(formData.get("name") || "").trim();
    const email = String(formData.get("email") || "").trim();
    const company = String(formData.get("company") || "").trim();
    const startingScope = String(formData.get("starting_scope") || "").trim();
    const interfaces = formData
      .getAll("interfaces")
      .map((val) => String(val).trim())
      .filter(Boolean);
    const datasets = formData
      .getAll("datasets")
      .map((val) => String(val).trim())
      .filter(Boolean);
    const useCase = String(formData.get("use_case") || "").trim();

    if (!name || !company || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      feedback.classList.add("is-error");
      feedback.textContent = "Please enter your name, company, and a valid work email.";
      return;
    }

    if (interfaces.length === 0) {
      feedback.classList.add("is-error");
      feedback.textContent = "Select at least one interface (REST, Python SDK, MCP, or Parquet).";
      return;
    }

    if (!WEB3FORMS_ACCESS_KEY) {
      feedback.textContent = `API key request prepared for ${company}. Contact ${CONTACT_EMAIL} to receive your credentials.`;
      form.reset();
      applyAllowlistedQueryDefaults(form);
      return;
    }

    submitBtn.disabled = true;
    feedback.textContent = "Submitting API key request...";
    try {
      const payload = {
        access_key: WEB3FORMS_ACCESS_KEY,
        subject: `[GridCarta API Key] ${company} (${interfaces.join(", ")})`,
        from_name: name,
        email,
        company,
        starting_scope: startingScope,
        interfaces: interfaces.join(", "),
        datasets: datasets.join(", ") || "Not specified",
        use_case: useCase || "Not specified",
        referral_source: referralSource,
      };
      const resp = await fetch(WEB3FORMS_ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const result = await resp.json().catch(() => null);
      if (!result || result.success !== true) {
        throw new Error("Form submission rejected");
      }
      feedback.textContent =
        "API key request received — we will provision and email your credentials within one business day.";
      form.reset();
      applyAllowlistedQueryDefaults(form);
    } catch {
      feedback.classList.add("is-error");
      feedback.textContent = "Submission error — please try again shortly.";
    } finally {
      submitBtn.disabled = false;
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  const yearEl = document.getElementById("footer-year");
  if (yearEl) {
    yearEl.textContent = String(new Date().getFullYear());
  }
  initApiKeyForm();
});
