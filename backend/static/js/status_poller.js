import { request, setText, uploadPhoto } from "./api.js";
import { syncChoices } from "./choices.js";

const intervalMs = 5000;
const orderList = document.querySelector("[data-orders]");
const detail = document.querySelector("[data-order-detail]");
const toast = document.querySelector("[data-status-toast]");
const dates = new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short", timeStyle: "short", timeZone: "Europe/Moscow",
});
let toastTimer;
let refreshing = false;

function orderPath(id) {
    return "orders/" + encodeURIComponent(id) + "/";
}

function downloadHref(photo) {
    const link = new URL(photo.download_url, window.location.origin);
    const path = "/api/v1/photos/" + encodeURIComponent(photo.id) + "/download/";
    return link.origin === window.location.origin && link.pathname === path ? link.href : null;
}

function updateStatus(card, order) {
    const badge = card.querySelector("[data-order-status]");
    if (badge.dataset.orderStatus === order.status) return;
    badge.dataset.orderStatus = order.status;
    setText(badge, order.status_label);
    if (toast) {
        setText(toast, "Заказ " + order.order_number + " · " + order.status_label);
        toast.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { toast.hidden = true; }, 5000);
    }
}

function refreshHistory(container, history) {
    const signature = JSON.stringify(history);
    if (container.dataset.signature === signature) return;
    container.dataset.signature = signature;
    const entries = history.map(entry => {
        const line = document.createElement("li");
        const time = document.createElement("time");
        const status = document.createElement("strong");
        time.dateTime = entry.changed_at;
        setText(time, dates.format(new Date(entry.changed_at)));
        setText(status, entry.status_label);
        line.append(time, status);
        if (entry.comment) {
            const comment = document.createElement("p");
            setText(comment, entry.comment);
            line.append(comment);
        }
        return line;
    });
    if (entries.length === 0) {
        const empty = document.createElement("li");
        setText(empty, "Записей пока нет.");
        entries.push(empty);
    }
    container.replaceChildren(...entries);
}

function refreshPhotos(order) {
    const photos = order.photos
        .filter(photo => !photo.is_deleted_from_storage && photo.download_url)
        .map(photo => ({ ...photo, href: downloadHref(photo) }))
        .filter(photo => photo.href);
    const signature = JSON.stringify(photos.map(photo => [photo.id, photo.original_name]));
    const list = detail.querySelector("[data-order-photos]");
    if (signature === list.dataset.signature) {
        Array.from(list.querySelectorAll("a")).forEach((link, index) => {
            link.href = photos[index].href;
        });
        return;
    }
    list.dataset.signature = signature;
    const select = detail.querySelector("[data-clarification-form] [name=photo_id]");
    const previousSelection = select.value;
    select.replaceChildren(...photos.map(photo => new Option(photo.original_name, photo.id)));
    if (photos.some(photo => photo.id === previousSelection)) select.value = previousSelection;
    const links = photos.map(photo => {
        const item = document.createElement("li");
        const link = document.createElement("a");
        link.href = photo.href;
        setText(link, photo.original_name);
        item.append(link);
        return item;
    });
    if (links.length === 0) {
        const empty = document.createElement("li");
        setText(empty, "Файлы недоступны.");
        links.push(empty);
    }
    list.replaceChildren(...links);
    syncChoices(detail);
}

function renderDetail(order) {
    updateStatus(detail, order);
    refreshHistory(detail.querySelector("[data-history]"), order.history);
    refreshPhotos(order);
    const clarification = detail.querySelector("[data-clarification]");
    clarification.hidden = order.status !== "NEEDS_CLARIFICATION";
    setText(clarification.querySelector("[data-clarification-comment]"), order.clarification_comment);
    const pickupCode = detail.querySelector("[data-pickup-code]");
    pickupCode.hidden = !order.pickup_code;
    setText(pickupCode.querySelector("dd"), order.pickup_code || "");
}

async function refreshOrders() {
    if (document.hidden || refreshing) return;
    refreshing = true;
    try {
        if (detail) {
            const order = await request(orderPath(detail.dataset.orderId));
            renderDetail(order);
        } else if (orderList) {
            const orders = await request("orders/");
            const byId = new Map(orders.map(order => [order.id, order]));
            orderList.querySelectorAll("[data-order-id]").forEach(card => {
                const order = byId.get(card.dataset.orderId);
                if (order) updateStatus(card, order);
            });
        }
    } catch {
        // Keep the last known state if polling cannot reach the server.
    } finally {
        refreshing = false;
    }
}

if (detail || orderList) {
    setInterval(refreshOrders, intervalMs);
    document.addEventListener("visibilitychange", refreshOrders);
}

const clarificationForm = detail?.querySelector("[data-clarification-form]");
if (clarificationForm) {
    syncChoices(clarificationForm);
    let replacement = null;
    const photoInput = clarificationForm.elements.namedItem("file");
    const errorMessage = clarificationForm.querySelector("[data-clarification-error]");
    clarificationForm.addEventListener("submit", async event => {
        event.preventDefault();
        const agree = event.submitter?.value === "agree";
        const buttons = Array.from(clarificationForm.querySelectorAll("button[type=submit]"));
        const selectedPhoto = clarificationForm.elements.namedItem("photo_id").value;
        const file = photoInput.files[0];
        if (!agree && (!file || !selectedPhoto)) {
            setText(errorMessage, "Выберите исходную фотографию и файл для замены.");
            return;
        }
        buttons.forEach(button => { button.disabled = true; });
        const original = clarificationForm.elements.namedItem("photo_id");
        original.disabled = true;
        syncChoices(clarificationForm);
        setText(errorMessage, "");
        try {
            if (replacement && (agree || replacement.file !== file)) {
                await request("photos/" + encodeURIComponent(replacement.id) + "/", {
                    method: "DELETE",
                });
                replacement = null;
            }
            if (!agree && !replacement) {
                const uploaded = await uploadPhoto(file);
                replacement = { file, id: uploaded.id };
            }
            const data = agree ? { agree_as_is: true } : {
                photo_id: selectedPhoto, replacement_photo_id: replacement.id,
            };
            const order = await request(
                orderPath(detail.dataset.orderId) + "clarification-response/",
                { method: "POST", data },
            );
            replacement = null;
            photoInput.value = "";
            renderDetail(order);
        } catch (error) {
            setText(errorMessage, error.message);
        } finally {
            buttons.forEach(button => { button.disabled = false; });
            original.disabled = false;
            syncChoices(clarificationForm);
        }
    });
}
