import { money, request, setText, uploadPhoto } from "./api.js";
import { syncChoices } from "./choices.js";

const editor = document.querySelector("[data-order-editor]");
const form = editor.querySelector("#order-form");
const photoInput = editor.querySelector("#order-photos");
const rows = editor.querySelector("[data-photo-rows]");
const template = document.querySelector("#photo-row-template");
const pickup = form.elements.namedItem("pickup_salon_id");
const confirm = form.querySelector("[data-confirm-order]");
const cancel = form.querySelector("[data-cancel-order]");
const empty = editor.querySelector("[data-empty-draft]");
const total = form.querySelector("[data-order-total]");
const orderError = form.querySelector("[data-order-error]");
const uploadErrors = editor.querySelector("[data-upload-errors]");
const progress = editor.querySelector("[data-upload-progress]");

let services = [];
let catalogReady = false;
let busy = false;
let quoteIsCurrent = false;
let priceTimer;
let pricingRequest;

function items() {
    return Array.from(rows.children, row => ({
        photo_id: row.dataset.photoId,
        service_id: row.querySelector("[name=service_id]").value,
        width_cm: row.querySelector("[name=width_cm]").value,
        height_cm: row.querySelector("[name=height_cm]").value,
        quantity: row.querySelector("[name=quantity]").value,
        material: row.querySelector("[name=material]").value,
        options: Array.from(row.querySelectorAll("[name=options]:checked"), input => input.value),
    }));
}

function updateControls() {
    const hasPhotos = Boolean(rows.children.length);
    photoInput.disabled = busy || !catalogReady;
    pickup.disabled = busy || !catalogReady || pickup.options.length <= 1;
    confirm.disabled = busy || !quoteIsCurrent || !pickup.value;
    cancel.disabled = busy || !hasPhotos;
    empty.hidden = hasPhotos;
    for (const row of rows.children) {
        row.querySelector("fieldset").disabled = busy || !catalogReady;
        row.querySelector("[data-remove-photo]").disabled = busy;
        row.querySelector("[data-copy-settings]").hidden = rows.children.length < 2;
    }
    syncChoices(editor);
}

function option(value, label) {
    return new Option(label, value);
}

function catalogNames(value) {
    if (Array.isArray(value)) {
        return value.map(entry => (typeof entry === "string" ? entry : entry?.name))
            .filter(Boolean);
    }
    return Object.keys(value || {});
}

function setPreset(row) {
    const preset = row.querySelector("[name=preset]").value;
    const custom = row.querySelector("[data-custom-size]");
    custom.hidden = preset !== "custom";
    if (custom.hidden) {
        const [width, height] = preset.split("x");
        row.querySelector("[name=width_cm]").value = width;
        row.querySelector("[name=height_cm]").value = height;
    }
}

function updateServiceOptions(row) {
    const serviceId = row.querySelector("[name=service_id]").value;
    const service = services.find(entry => entry.id === serviceId);
    const material = row.querySelector("[name=material]");
    const options = row.querySelector("[data-options]");
    const names = catalogNames(service?.allowed_materials);
    material.replaceChildren(...(names.length
        ? names.map(name => option(name, name))
        : [option("", "Без выбора")]));
    const decorations = catalogNames(service?.allowed_options);
    options.replaceChildren(...decorations.map(name => {
        const label = document.createElement("label");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.name = "options";
        box.value = name;
        label.append(box, document.createTextNode(name));
        return label;
    }));
    row.querySelector("[data-option-group]").hidden = decorations.length === 0;
}

function copyPrintSettings(source) {
    for (const row of rows.children) {
        if (row === source) continue;
        row.querySelector("[name=service_id]").value = source.querySelector("[name=service_id]").value;
        updateServiceOptions(row);
        for (const name of ["preset", "width_cm", "height_cm", "quantity", "material"]) {
            row.querySelector("[name=" + name + "]").value = source.querySelector(
                "[name=" + name + "]"
            ).value;
        }
        setPreset(row);
        const selected = new Set(
            Array.from(source.querySelectorAll("[name=options]:checked"), input => input.value)
        );
        row.querySelectorAll("[name=options]").forEach(input => {
            input.checked = selected.has(input.value);
        });
    }
    scheduleQuote();
}

function addRow(photo) {
    const row = template.content.firstElementChild.cloneNode(true);
    row.dataset.photoId = photo.id;
    setText(row.querySelector("[data-photo-name]"), photo.original_name);
    setText(row.querySelector("[data-photo-legend]"), "Печать фотографии " + photo.original_name);
    row.querySelector("[name=service_id]").replaceChildren(...services.map(service =>
        option(service.id, service.name)
    ));
    updateServiceOptions(row);
    setPreset(row);

    row.addEventListener("change", event => {
        if (event.target.name === "service_id") updateServiceOptions(row);
        if (event.target.name === "preset") setPreset(row);
        scheduleQuote();
    });
    row.addEventListener("input", event => {
        if (event.target.type === "number") scheduleQuote();
    });
    row.querySelector("[data-copy-settings]").addEventListener("click", () => copyPrintSettings(row));
    row.querySelector("[data-remove-photo]").addEventListener("click", () => discard([row], false));
    rows.append(row);
}

function inputsAreValid() {
    return Array.from(rows.querySelectorAll("input[type=number], select[name=service_id]"))
        .every(field => field.checkValidity());
}

function scheduleQuote() {
    clearTimeout(priceTimer);
    pricingRequest?.abort();
    quoteIsCurrent = false;
    setText(total, "—");
    rows.querySelectorAll("[data-line-price]").forEach(price => setText(price, "—"));
    updateControls();
    if (catalogReady && pickup.options.length > 1 && rows.children.length && !busy) {
        priceTimer = setTimeout(calculatePrice, 240);
    }
}

async function calculatePrice() {
    if (!inputsAreValid()) {
        setText(orderError, "Проверьте размеры и тираж фотографий.");
        return;
    }
    const controller = new AbortController();
    pricingRequest = controller;
    setText(orderError, "");
    try {
        const quote = await request("orders/calculate-price/", {
            method: "POST",
            data: { items: items() },
            signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setText(total, money(quote.total_price));
        Array.from(rows.children).forEach((row, index) => {
            setText(row.querySelector("[data-line-price]"), money(quote.item_prices[index]));
        });
        quoteIsCurrent = true;
        updateControls();
    } catch (error) {
        if (!controller.signal.aborted) setText(orderError, error.message);
    }
}

async function discard(removedRows, cancelOrder) {
    if (busy) return;
    busy = true;
    updateControls();
    const results = await Promise.allSettled(removedRows.map(async row => {
        await request("photos/" + encodeURIComponent(row.dataset.photoId) + "/", {
            method: "DELETE",
        });
        row.remove();
    }));
    const failed = results.filter(result => result.status === "rejected");
    busy = false;
    if (cancelOrder && !failed.length) {
        window.location.assign(editor.dataset.orderListUrl);
        return;
    }
    scheduleQuote();
    if (failed.length) {
        const message = "Не удалось удалить фотографии. " + failed[0].reason.message;
        const entry = document.createElement("li");
        setText(entry, message);
        uploadErrors.append(entry);
    }
}

photoInput.addEventListener("change", async () => {
    const files = Array.from(photoInput.files);
    if (busy || !catalogReady || files.length === 0) return;
    busy = true;
    photoInput.value = "";
    scheduleQuote();
    uploadErrors.replaceChildren();
    progress.hidden = false;
    progress.value = 0;
    for (const [index, file] of files.entries()) {
        try {
            const photo = await uploadPhoto(file, fraction => {
                progress.value = (index + fraction) / files.length * 100;
            });
            addRow(photo);
        } catch (error) {
            const entry = document.createElement("li");
            setText(entry, file.name + " — " + error.message);
            uploadErrors.append(entry);
        }
        progress.value = (index + 1) / files.length * 100;
    }
    progress.hidden = true;
    busy = false;
    scheduleQuote();
});

pickup.addEventListener("change", updateControls);
cancel.addEventListener("click", () => discard(Array.from(rows.children), true));

form.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || !quoteIsCurrent || !pickup.value || !inputsAreValid()) return;
    busy = true;
    updateControls();
    try {
        const order = await request("orders/", {
            method: "POST",
            data: { items: items(), pickup_salon_id: pickup.value },
        });
        window.location.assign(editor.dataset.orderListUrl + encodeURIComponent(order.id) + "/");
    } catch (error) {
        setText(orderError, error.message);
        busy = false;
        updateControls();
    }
});

async function loadCatalog() {
    updateControls();
    const drafts = JSON.parse(document.querySelector("#draft-photos").textContent);
    try {
        const [salons, availableServices] = await Promise.all([
            request("salons/"), request("services/"),
        ]);
        services = availableServices.filter(service => service.service_type !== "document_photo");
        pickup.append(...salons.filter(salon => salon.is_active !== false).map(salon => {
            const entry = option(salon.id, salon.name + " · " + salon.address);
            entry.dataset.title = salon.name;
            entry.dataset.detail = salon.address;
            return entry;
        }));
        catalogReady = services.length > 0;
        if (services.length === 0) setText(orderError, "Сейчас нет доступных услуг печати.");
        else if (pickup.options.length <= 1) setText(orderError, "Сейчас нет доступных салонов выдачи.");
    } catch (error) {
        setText(orderError, error.message);
    }
    drafts.forEach(addRow);
    scheduleQuote();
}

loadCatalog();
