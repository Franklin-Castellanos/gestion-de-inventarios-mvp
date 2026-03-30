const state = {
  categories: [],
  units: [],
  conversions: [],
  families: [],
  products: [],
  presentations: [],
  inventoryStock: [],
  inventoryMovements: [],
  inventoryFilters: {
    productId: "",
    dateFrom: "",
    dateTo: "",
  },
  ui: {
    conversionsExpanded: false,
    categoryGroups: {},
  },
  unitFilters: {
    search: "",
    category: "all",
    base: "all",
    active: "all",
  },
};

const categoryLabels = {
  mass: "Masa",
  volume: "Volumen",
  count: "Unidad",
};

const systemCategoryOrder = ["mass", "volume", "count"];

const routeMeta = {
  "#/config/unidades": {
    eyebrow: "Configuración",
    title: "Unidades",
    description: "Administra categorías, unidades, relaciones de conversión y jerarquías de medida.",
    viewId: "view-config-unidades",
  },
  "#/config/presentaciones": {
    eyebrow: "Configuración",
    title: "Presentaciones",
    description: "Define cómo compras o registras los productos.",
    viewId: "view-config-presentaciones",
  },
  "#/config/familias": {
    eyebrow: "Configuración",
    title: "Familias",
    description: "Agrupa productos equivalentes aunque cambie la marca o el proveedor.",
    viewId: "view-config-familias",
  },
  "#/productos": {
    eyebrow: "Productos",
    title: "Creación de productos",
    description: "Crea productos y asígnales su familia y presentación desde el flujo operativo base.",
    viewId: "view-productos",
  },
  "#/inventario": {
    eyebrow: "Inventario",
    title: "Operación base",
    description: "Registra ingresos y ajustes, consulta stock en unidad base y revisa el historial operativo.",
    viewId: "view-inventario",
  },
};

const globalMessage = document.getElementById("global-message");

function sanitizeText(value) {
  if (typeof value !== "string") {
    return value;
  }

  let normalized = value;
  if (/[ÃÂâ]/.test(normalized)) {
    try {
      normalized = decodeURIComponent(escape(normalized));
    } catch {}
  }

  return normalized.normalize("NFC");
}

function sanitizePayload(value) {
  if (Array.isArray(value)) {
    return value.map(sanitizePayload);
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, sanitizePayload(item)])
    );
  }
  return sanitizeText(value);
}

function escapeHtml(value) {
  return String(sanitizeText(value))
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatDateTime(value) {
  if (!value) {
    return "-";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return escapeHtml(value);
  }
  return escapeHtml(parsed.toLocaleString("es-CO"));
}

function showMessage(message, type = "success") {
  globalMessage.textContent = sanitizeText(message);
  globalMessage.className = `message ${type}`;
  setTimeout(() => {
    globalMessage.className = "message hidden";
    globalMessage.textContent = "";
  }, 3500);
}

function categoryLabel(name) {
  return sanitizeText(categoryLabels[name] || name);
}

function baseUnitForCategory(categoryName) {
  return state.units.find((unit) => unit.category_name === categoryName && Boolean(unit.is_base));
}

async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });

  if (!response.ok) {
    let detail = "Ocurrió un error.";
    try {
      const payload = await response.json();
      detail = sanitizeText(payload.detail || detail);
    } catch {}
    throw new Error(detail);
  }

  if (response.status === 204) {
    return null;
  }

  return sanitizePayload(await response.json());
}

function optionMarkup(items, labelBuilder, placeholder = "Selecciona una opción") {
  return [
    `<option value="">${escapeHtml(placeholder)}</option>`,
    ...items.map((item) => `<option value="${item.id}">${escapeHtml(labelBuilder(item))}</option>`),
  ].join("");
}

function activeUnits() {
  return state.units.filter((unit) => Boolean(unit.is_active));
}

function renderUnitFormOptions() {
  const categorySelect = document.getElementById("unit-category");
  const previousCategoryValue = categorySelect.value;
  const orderedCategories = systemCategoryOrder
    .map((categoryName) => state.categories.find((category) => category.name === categoryName))
    .filter(Boolean);
  categorySelect.innerHTML = [
    '<option value="">Selecciona una categoría</option>',
    ...orderedCategories.map((category) => {
      const baseUnit = baseUnitForCategory(category.name);
      const baseLabel = baseUnit ? ` · base ${baseUnit.name} (${baseUnit.symbol})` : "";
      return `<option value="${category.id}">${escapeHtml(`${categoryLabel(category.name)}${baseLabel}`)}</option>`;
    }),
  ].join("");
  if (previousCategoryValue && [...categorySelect.options].some((option) => option.value === previousCategoryValue)) {
    categorySelect.value = previousCategoryValue;
  } else {
    categorySelect.value = "";
  }

  const categoryFilter = document.getElementById("units-filter-type");
  categoryFilter.innerHTML = [
    '<option value="all">Todas</option>',
    ...orderedCategories.map(
      (category) =>
        `<option value="${escapeHtml(category.name)}">${escapeHtml(categoryLabel(category.name))}</option>`
    ),
  ].join("");

  const unitOptions = optionMarkup(
    activeUnits(),
    (unit) => `${unit.name} (${unit.symbol}) · ${categoryLabel(unit.category_name)}`
  );
  document.getElementById("presentation-unit").innerHTML = unitOptions;
  document.getElementById("conversion-from-unit").innerHTML = unitOptions;
  document.getElementById("conversion-to-unit").innerHTML = unitOptions;
  document.getElementById("conversion-form-from").innerHTML = unitOptions;
  document.getElementById("conversion-form-to").innerHTML = unitOptions;

  const activeProducts = state.products.filter((product) => Boolean(product.is_active));
  const productOptions = optionMarkup(
    activeProducts,
    (product) => `${product.name} · ${product.brand}`
  );
  document.getElementById("receipt-product").innerHTML = productOptions;
  document.getElementById("adjustment-product").innerHTML = productOptions;
  document.getElementById("movements-filter-product").innerHTML = optionMarkup(
    activeProducts,
    (product) => `${product.name} · ${product.brand}`,
    "Todos"
  );
  syncAdjustmentUnits();
}

function unitsForSelectedProduct(productId) {
  const product = state.products.find((item) => item.id === Number(productId));
  if (!product) {
    return [];
  }
  return activeUnits().filter((unit) => unit.category_id === product.category_id);
}

function syncAdjustmentUnits() {
  const productId = document.getElementById("adjustment-product").value;
  const unitSelect = document.getElementById("adjustment-unit");
  const options = optionMarkup(
    unitsForSelectedProduct(productId),
    (unit) => `${unit.name} (${unit.symbol})`
  );
  unitSelect.innerHTML = options;
}

function syncReceiptTotal() {
  const quantity = Number(document.getElementById("receipt-form").elements.quantity.value || 0);
  const unitCost = Number(document.getElementById("receipt-unit-cost").value || 0);
  document.getElementById("receipt-total-cost").value = (quantity * unitCost).toFixed(2);
}

function renderUnits() {
  const groupsContainer = document.getElementById("units-groups");
  const empty = document.getElementById("units-empty");

  const filtered = [...state.units]
    .filter((unit) => {
      const search = state.unitFilters.search.trim().toLowerCase();
      const matchesSearch =
        !search ||
        unit.name.toLowerCase().includes(search) ||
        unit.symbol.toLowerCase().includes(search);
      const matchesCategory =
        state.unitFilters.category === "all" ||
        unit.category_name === state.unitFilters.category;
      const matchesBase =
        state.unitFilters.base === "all" ||
        (state.unitFilters.base === "yes" ? Boolean(unit.is_base) : !unit.is_base);
      const matchesActive =
        state.unitFilters.active === "all" ||
        (state.unitFilters.active === "yes" ? Boolean(unit.is_active) : !unit.is_active);
      return matchesSearch && matchesCategory && matchesBase && matchesActive;
    })
    .sort((left, right) => {
      const byCategory = left.category_name.localeCompare(right.category_name);
      if (byCategory !== 0) return byCategory;
      if (left.is_base !== right.is_base) return Number(right.is_base) - Number(left.is_base);
      if (left.factor_conversion_base !== right.factor_conversion_base) {
        return left.factor_conversion_base - right.factor_conversion_base;
      }
      return left.name.localeCompare(right.name, "es", { sensitivity: "base" });
    });

  empty.textContent =
    state.units.length === 0
      ? "Aún no hay unidades creadas."
      : "No hay unidades que coincidan con los filtros actuales.";
  empty.classList.toggle("hidden", filtered.length > 0);

  const grouped = state.categories
    .map((category) => ({
      category,
      units: filtered.filter((unit) => unit.category_name === category.name),
    }))
    .filter((group) => group.units.length > 0);

  groupsContainer.innerHTML = grouped
    .map(({ category, units }) => {
      const expanded = state.ui.categoryGroups[category.name] !== false;
      return `
        <section class="unit-category-group">
          <button
            type="button"
            class="unit-category-toggle"
            data-action="toggle-unit-group"
            data-category="${escapeHtml(category.name)}"
            aria-expanded="${expanded ? "true" : "false"}"
          >
            <span>${escapeHtml(categoryLabel(category.name))}</span>
            <span class="chevron" aria-hidden="true">▾</span>
          </button>
          <div class="units-category-table ${expanded ? "" : "hidden"}">
            <table>
              <thead>
                <tr>
                  <th>Nombre</th>
                  <th>Símbolo</th>
                  <th>Categoría</th>
                  <th>Base</th>
                  <th>Factor a base</th>
                  <th>Activa</th>
                  <th>Acción</th>
                </tr>
              </thead>
              <tbody>
                ${units
                  .map(
                    (unit) => `
                      <tr class="${unit.is_base ? "base-row" : ""}">
                        <td class="${unit.is_base ? "base-name" : ""}">${escapeHtml(unit.name)}</td>
                        <td>${escapeHtml(unit.symbol)}</td>
                        <td>${escapeHtml(categoryLabel(unit.category_name))}</td>
                        <td>${unit.is_base ? '<span class="base-badge">Base</span>' : ""}</td>
                        <td>${escapeHtml(unit.factor_conversion_base)}</td>
                        <td>
                          <button
                            class="toggle ${unit.is_active ? "active" : ""}"
                            type="button"
                            aria-label="Cambiar estado"
                            data-action="toggle-unit-active"
                            data-id="${unit.id}"
                            data-active="${unit.is_active ? "true" : "false"}"
                          ></button>
                        </td>
                        <td><button class="delete" data-entity="unit" data-id="${unit.id}">Eliminar</button></td>
                      </tr>
                    `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </section>
      `;
    })
    .join("");

  renderHierarchy(filtered);
}
function renderHierarchy(units) {
  const container = document.getElementById("units-hierarchy");
  const groups = state.categories.map((category) => {
    const categoryUnits = units.filter((unit) => unit.category_name === category.name);
    return `
      <div class="hierarchy-group">
        <strong>${escapeHtml(categoryLabel(category.name))}</strong>
        ${categoryUnits
          .map(
            (unit) =>
              `<span class="hierarchy-item">1 ${escapeHtml(unit.symbol)} ${unit.is_base ? "(Base)" : `(${unit.factor_conversion_base})`}</span>`
          )
          .join("")}
      </div>
    `;
  });
  container.innerHTML = groups.join("");
}

function renderConversions() {
  const body = document.getElementById("conversions-body");
  body.innerHTML = state.conversions
    .sort((left, right) => {
      const leftCategory =
        state.units.find((unit) => unit.id === left.from_unit_id)?.category_name || "";
      const rightCategory =
        state.units.find((unit) => unit.id === right.from_unit_id)?.category_name || "";
      return `${leftCategory}-${left.from_unit_name}-${left.to_unit_name}`.localeCompare(
        `${rightCategory}-${right.from_unit_name}-${right.to_unit_name}`
      );
    })
    .map(
      (conversion) => `
        <tr>
          <td>${escapeHtml(conversion.from_unit_name)} (${escapeHtml(conversion.from_unit_symbol)})</td>
          <td>${escapeHtml(conversion.to_unit_name)} (${escapeHtml(conversion.to_unit_symbol)})</td>
          <td>${escapeHtml(conversion.factor)}</td>
          <td><button class="delete" data-entity="unit-conversion" data-id="${conversion.id}">Eliminar</button></td>
        </tr>
      `
    )
    .join("");

  const toggle = document.getElementById("conversions-toggle");
  const panel = document.getElementById("conversions-panel");
  if (toggle && panel) {
    toggle.setAttribute("aria-expanded", state.ui.conversionsExpanded ? "true" : "false");
    panel.classList.toggle("hidden", !state.ui.conversionsExpanded);
  }
}
function renderFamilies() {
  const body = document.getElementById("families-body");
  const empty = document.getElementById("families-empty");

  empty.classList.toggle("hidden", state.families.length > 0);
  body.innerHTML = state.families
    .map(
      (family) => `
        <tr>
          <td>${escapeHtml(family.name)}</td>
          <td>
            <div class="button-row">
              <button class="linkish" data-action="edit-family" data-id="${family.id}">Editar</button>
              <button class="delete" data-entity="family" data-id="${family.id}">Eliminar</button>
            </div>
          </td>
        </tr>
      `
    )
    .join("");

  document.getElementById("product-family").innerHTML = optionMarkup(
    state.families,
    (family) => family.name
  );
}

function renderPresentations() {
  const body = document.getElementById("presentations-body");
  const empty = document.getElementById("presentations-empty");

  empty.classList.toggle("hidden", state.presentations.length > 0);
  body.innerHTML = state.presentations
    .map(
      (presentation) => `
        <tr>
          <td>${escapeHtml(presentation.name)}</td>
          <td>${presentation.unit_quantity}</td>
          <td>${escapeHtml(presentation.unit_name)}</td>
          <td><button class="delete" data-entity="presentation" data-id="${presentation.id}">Eliminar</button></td>
        </tr>
      `
    )
    .join("");

  document.getElementById("product-presentation").innerHTML = optionMarkup(
    state.presentations,
    (presentation) => `${presentation.name} · ${presentation.unit_quantity} ${presentation.unit_symbol}`
  );
}

function renderProducts() {
  const body = document.getElementById("products-body");
  const empty = document.getElementById("products-empty");

  empty.classList.toggle("hidden", state.products.length > 0);
  body.innerHTML = state.products
    .map(
      (product) => `
        <tr>
          <td>${escapeHtml(product.name)}</td>
          <td>${escapeHtml(product.brand)}</td>
          <td>${escapeHtml(product.family_name)}</td>
          <td>${escapeHtml(product.presentation_name || "-")}</td>
          <td>${escapeHtml(product.quantity)}</td>
          <td><button class="delete" data-entity="product" data-id="${product.id}">Eliminar</button></td>
        </tr>
      `
    )
    .join("");
}

function renderInventoryStock() {
  const body = document.getElementById("inventory-stock-body");
  const empty = document.getElementById("inventory-stock-empty");
  empty.classList.toggle("hidden", state.inventoryStock.length > 0);
  body.innerHTML = state.inventoryStock
    .map(
      (item) => `
        <tr>
          <td>${escapeHtml(item.product_name)} · ${escapeHtml(item.product_brand)}</td>
          <td>${escapeHtml(item.family_name)}</td>
          <td>${escapeHtml(item.stock_base_quantity)} ${escapeHtml(item.base_unit_symbol)}</td>
          <td>${
            item.presentation_name && item.presentation_equivalent !== null
              ? `${escapeHtml(item.presentation_equivalent)} × ${escapeHtml(item.presentation_name)}`
              : "-"
          }</td>
        </tr>
      `
    )
    .join("");
}

function renderInventoryMovements() {
  const body = document.getElementById("inventory-movements-body");
  const empty = document.getElementById("inventory-movements-empty");
  empty.classList.toggle("hidden", state.inventoryMovements.length > 0);
  body.innerHTML = state.inventoryMovements
    .map(
      (movement) => `
        <tr>
          <td>${formatDateTime(movement.created_at)}</td>
          <td>${escapeHtml(movement.product_name)} · ${escapeHtml(movement.product_brand)}</td>
          <td>${escapeHtml(movement.movement_type)}</td>
          <td>${escapeHtml(movement.quantity)} ${escapeHtml(movement.unit_symbol)}</td>
          <td>${escapeHtml(movement.quantity_base)} ${escapeHtml(movement.base_unit_symbol)}</td>
          <td>${movement.total_cost !== null ? escapeHtml(Number(movement.total_cost).toFixed(2)) : "-"}</td>
          <td>${escapeHtml(movement.reason || "-")}</td>
        </tr>
      `
    )
    .join("");
}

function currentRoute() {
  return routeMeta[window.location.hash] ? window.location.hash : "#/productos";
}

function buildInventoryMovementsPath() {
  const params = new URLSearchParams();
  if (state.inventoryFilters.productId) {
    params.set("product_id", state.inventoryFilters.productId);
  }
  if (state.inventoryFilters.dateFrom) {
    params.set("date_from", state.inventoryFilters.dateFrom);
  }
  if (state.inventoryFilters.dateTo) {
    params.set("date_to", state.inventoryFilters.dateTo);
  }
  const query = params.toString();
  return query ? `/api/inventory/movements?${query}` : "/api/inventory/movements";
}

async function refreshInventoryData({ showErrors = false } = {}) {
  try {
    state.inventoryStock = await request("/api/inventory/stock");
    state.inventoryMovements = await request(buildInventoryMovementsPath());
    renderInventoryStock();
    renderInventoryMovements();
  } catch (error) {
    state.inventoryStock = [];
    state.inventoryMovements = [];
    renderInventoryStock();
    renderInventoryMovements();
    if (showErrors) {
      showMessage(error.message, "error");
    }
  }
}

async function renderConversionPreview() {
  const quantity = Number(document.getElementById("conversion-quantity").value);
  const fromUnitId = Number(document.getElementById("conversion-from-unit").value);
  const toUnitId = Number(document.getElementById("conversion-to-unit").value);
  const resultInput = document.getElementById("conversion-result");

  if (!quantity || !fromUnitId || !toUnitId) {
    resultInput.value = "";
    return;
  }

  try {
    const response = await request("/api/units/convert", {
      method: "POST",
      body: JSON.stringify({
        quantity,
        from_unit_id: fromUnitId,
        to_unit_id: toUnitId,
      }),
    });
    resultInput.value = response.converted_quantity;
  } catch (error) {
    resultInput.value = "";
    showMessage(error.message, "error");
  }
}

async function refreshCatalog() {
  const payload = await request("/api/catalog");
  state.categories = payload.categories;
  state.units = payload.units;
  state.conversions = payload.conversions;
  state.families = payload.families;
  state.products = payload.products;
  state.presentations = payload.presentations;
  renderUnitFormOptions();
  renderUnits();
  renderConversions();
  renderFamilies();
  renderPresentations();
  renderProducts();
  await refreshInventoryData({ showErrors: currentRoute() === "#/inventario" });
  await renderConversionPreview();
}

function resetFamilyForm() {
  const form = document.getElementById("family-form");
  form.reset();
  form.family_id.value = "";
  document.getElementById("family-cancel").classList.add("hidden");
}

function syncUnitFactor() {
  const factorInput = document.getElementById("unit-factor");
  if (!factorInput) {
    return;
  }
  factorInput.value = factorInput.value || "";
  factorInput.readOnly = false;
}

function resetUnitForm() {
  const form = document.getElementById("unit-form");
  if (!(form instanceof HTMLFormElement)) {
    return;
  }
  form.querySelector('input[name="name"]').value = "";
  form.querySelector('input[name="symbol"]').value = "";
  form.querySelector('input[name="factor_conversion_base"]').value = "";
  form.querySelector('input[name="precision"]').value = "3";
  form.querySelector('select[name="rounding_type"]').value = "round";
  form.querySelector('input[name="active"]').checked = true;
  form.querySelector('select[name="category_id"]').value = "";
}

function syncUnitPrecision() {
  const categorySelect = document.getElementById("unit-category");
  const precisionInput = document.getElementById("unit-precision");
  const selectedCategory = state.categories.find(
    (category) => category.id === Number(categorySelect.value)
  );
  if (selectedCategory?.name === "count") {
    precisionInput.value = "0";
  }
}

function resetFormElement(formElement) {
  if (!(formElement instanceof HTMLFormElement)) {
    return;
  }
  formElement.reset();
}

function bindForms() {
  document.getElementById("unit-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const submitButton = formElement.querySelector('button[type="submit"]');
    const form = new FormData(formElement);
  const isBase = form.get("is_base") === "true";
    if (submitButton) {
      submitButton.disabled = true;
    }
    try {
      await request("/api/units", {
        method: "POST",
        body: JSON.stringify({
          name: form.get("name"),
          symbol: form.get("symbol"),
          category_id: Number(form.get("category_id")),
          is_base: isBase,
          is_active: form.get("active") === "on",
          precision: Number(form.get("precision")),
          rounding_type: form.get("rounding_type"),
          factor_conversion_base: isBase ? 1 : Number(form.get("factor_conversion_base")),
        }),
      });
      resetUnitForm();
      syncUnitFactor();
      syncUnitPrecision();
      await refreshCatalog();
      showMessage("Unidad creada.");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      if (submitButton) {
        submitButton.disabled = false;
      }
    }
  });

  document.getElementById("conversion-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const submitButton = formElement.querySelector('button[type="submit"]');
    const form = new FormData(formElement);
    if (submitButton) {
      submitButton.disabled = true;
    }
    try {
      await request("/api/unit-conversions", {
        method: "POST",
        body: JSON.stringify({
          from_unit_id: Number(form.get("from_unit_id")),
          to_unit_id: Number(form.get("to_unit_id")),
          factor: Number(form.get("factor")),
        }),
      });
      resetFormElement(formElement);
      await refreshCatalog();
      showMessage("Relación de conversión creada.");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      if (submitButton) {
        submitButton.disabled = false;
      }
    }
  });

  document.getElementById("presentation-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const submitButton = formElement.querySelector('button[type="submit"]');
    const form = new FormData(formElement);
    if (submitButton) {
      submitButton.disabled = true;
    }
    try {
      await request("/api/presentations", {
        method: "POST",
        body: JSON.stringify({
          name: form.get("name"),
          unit_quantity: Number(form.get("unit_quantity")),
          unit_id: Number(form.get("unit_id")),
        }),
      });
      resetFormElement(formElement);
      await refreshCatalog();
      showMessage("Presentación creada.");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      if (submitButton) {
        submitButton.disabled = false;
      }
    }
  });

  document.getElementById("family-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const familyId = formElement.family_id.value;
    const form = new FormData(formElement);
    const payload = { name: form.get("name") };

    try {
      if (familyId) {
        await request(`/api/families/${familyId}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        showMessage("Familia actualizada.");
      } else {
        await request("/api/families", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showMessage("Familia creada.");
      }
      resetFamilyForm();
      await refreshCatalog();
    } catch (error) {
      showMessage(error.message, "error");
    }
  });

  document.getElementById("family-cancel").addEventListener("click", () => {
    resetFamilyForm();
  });

  document.getElementById("product-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const submitButton = formElement.querySelector('button[type="submit"]');
    const form = new FormData(formElement);
    if (submitButton) {
      submitButton.disabled = true;
    }
    try {
      await request("/api/products", {
        method: "POST",
        body: JSON.stringify({
          name: form.get("name"),
          brand: form.get("brand"),
          expiration_date: form.get("expiration_date") || null,
          presentation_id: Number(form.get("presentation_id")),
          quantity: Number(form.get("quantity")),
          family_id: Number(form.get("family_id")),
        }),
      });
      resetFormElement(formElement);
      await refreshCatalog();
      showMessage("Producto creado.");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      if (submitButton) {
        submitButton.disabled = false;
      }
    }
  });

  document.getElementById("receipt-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const submitButton = formElement.querySelector('button[type="submit"]');
    const form = new FormData(formElement);
    if (submitButton) {
      submitButton.disabled = true;
    }
    try {
      await request("/api/inventory/receipts", {
        method: "POST",
        body: JSON.stringify({
          product_id: Number(form.get("product_id")),
          quantity: Number(form.get("quantity")),
          unit_cost: Number(form.get("unit_cost")),
          reason: form.get("reason") || null,
        }),
      });
      resetFormElement(formElement);
      syncReceiptTotal();
      await refreshCatalog();
      showMessage("Ingreso registrado.");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      if (submitButton) {
        submitButton.disabled = false;
      }
    }
  });

  document.getElementById("adjustment-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const submitButton = formElement.querySelector('button[type="submit"]');
    const form = new FormData(formElement);
    if (submitButton) {
      submitButton.disabled = true;
    }
    try {
      await request("/api/inventory/adjustments", {
        method: "POST",
        body: JSON.stringify({
          product_id: Number(form.get("product_id")),
          unit_id: Number(form.get("unit_id")),
          quantity: Number(form.get("quantity")),
          movement_type: form.get("movement_type"),
          reason: form.get("reason"),
        }),
      });
      resetFormElement(formElement);
      syncAdjustmentUnits();
      await refreshCatalog();
      showMessage("Ajuste registrado.");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      if (submitButton) {
        submitButton.disabled = false;
      }
    }
  });
}

function bindTableActions() {
  document.body.addEventListener("click", async (event) => {
    const editButton = event.target.closest("[data-action='edit-family']");
    if (editButton) {
      const familyId = Number(editButton.dataset.id);
      const family = state.families.find((item) => item.id === familyId);
      if (family) {
        const form = document.getElementById("family-form");
        form.family_id.value = family.id;
        form.name.value = family.name;
        document.getElementById("family-cancel").classList.remove("hidden");
        window.location.hash = "#/config/familias";
      }
      return;
    }

    const toggleButton = event.target.closest("[data-action='toggle-unit-active']");
    if (toggleButton) {
      const unitId = Number(toggleButton.dataset.id);
      const currentActive = toggleButton.dataset.active === "true";
      try {
        await request(`/api/units/${unitId}/active`, {
          method: "PATCH",
          body: JSON.stringify({ is_active: !currentActive }),
        });
        const unit = state.units.find((item) => item.id === unitId);
        if (unit) {
          unit.is_active = !currentActive;
        }
        renderUnits();
        renderUnitFormOptions();
        await renderConversionPreview();
        showMessage("Estado de unidad actualizado.");
      } catch (error) {
        showMessage(error.message, "error");
      }
      return;
    }

    const groupToggle = event.target.closest("[data-action='toggle-unit-group']");
    if (groupToggle) {
      const category = groupToggle.dataset.category;
      if (category) {
        const current = state.ui.categoryGroups[category] !== false;
        state.ui.categoryGroups[category] = !current;
        renderUnits();
      }
      return;
    }

    const conversionsToggle = event.target.closest("#conversions-toggle");
    if (conversionsToggle) {
      state.ui.conversionsExpanded = !state.ui.conversionsExpanded;
      renderConversions();
      return;
    }

    const deleteButton = event.target.closest("button.delete");
    if (!deleteButton) {
      return;
    }

    const entity = deleteButton.dataset.entity;
    const id = deleteButton.dataset.id;
    if (!entity || !id) {
      return;
    }

    const confirmed = window.confirm("¿Seguro que quieres eliminar este registro?");
    if (!confirmed) {
      return;
    }

    const pathMap = {
      unit: `/api/units/${id}`,
      family: `/api/families/${id}`,
      presentation: `/api/presentations/${id}`,
      product: `/api/products/${id}`,
      "unit-conversion": `/api/unit-conversions/${id}`,
    };

    try {
      await request(pathMap[entity], { method: "DELETE" });
      if (entity === "family") {
        resetFamilyForm();
      }
      await refreshCatalog();
      showMessage(entity === "unit" ? "Unidad desactivada." : "Registro eliminado.");
    } catch (error) {
      showMessage(error.message, "error");
    }
  });
}
function bindUnitControls() {
  document.getElementById("units-search").addEventListener("input", (event) => {
    state.unitFilters.search = event.target.value;
    renderUnits();
  });

  document.getElementById("units-filter-type").addEventListener("change", (event) => {
    state.unitFilters.category = event.target.value;
    renderUnits();
  });

  document.getElementById("units-filter-base").addEventListener("change", (event) => {
    state.unitFilters.base = event.target.value;
    renderUnits();
  });

  document.getElementById("units-filter-active").addEventListener("change", (event) => {
    state.unitFilters.active = event.target.value;
    renderUnits();
  });

  document.getElementById("unit-is-base").addEventListener("change", syncUnitFactor);
  document.getElementById("unit-category").addEventListener("change", syncUnitPrecision);
  document.getElementById("adjustment-product").addEventListener("change", syncAdjustmentUnits);
  document.getElementById("receipt-unit-cost").addEventListener("input", syncReceiptTotal);
  document.getElementById("receipt-form").elements.quantity.addEventListener("input", syncReceiptTotal);
  document.getElementById("movements-filter-apply").addEventListener("click", async () => {
    state.inventoryFilters.productId = document.getElementById("movements-filter-product").value;
    state.inventoryFilters.dateFrom = document.getElementById("movements-filter-from").value;
    state.inventoryFilters.dateTo = document.getElementById("movements-filter-to").value;
    try {
      state.inventoryMovements = await request(buildInventoryMovementsPath());
      renderInventoryMovements();
    } catch (error) {
      showMessage(error.message, "error");
    }
  });

  ["conversion-quantity", "conversion-from-unit", "conversion-to-unit"].forEach((id) => {
    document.getElementById(id).addEventListener("input", renderConversionPreview);
    document.getElementById(id).addEventListener("change", renderConversionPreview);
  });
}

function renderRoute() {
  const route = currentRoute();
  if (window.location.hash !== route) {
    window.location.hash = route;
    return;
  }

  const meta = routeMeta[route];
  document.getElementById("page-eyebrow").textContent = meta.eyebrow;
  document.getElementById("page-title").textContent = meta.title;
  document.getElementById("page-description").textContent = meta.description;

  document.querySelectorAll(".view").forEach((view) => {
    view.classList.toggle("hidden", view.id !== meta.viewId);
  });

  document.querySelectorAll("[data-route]").forEach((link) => {
    link.classList.toggle("active", link.dataset.route === route);
  });
}

async function main() {
  bindForms();
  bindTableActions();
  bindUnitControls();
  window.addEventListener("hashchange", async () => {
    renderRoute();
    if (currentRoute() === "#/inventario") {
      await refreshInventoryData({ showErrors: true });
    }
  });
  renderRoute();
  await refreshCatalog();
  syncUnitFactor();
  syncUnitPrecision();
  syncReceiptTotal();
}

main().catch((error) => showMessage(error.message, "error"));

