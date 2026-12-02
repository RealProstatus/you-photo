const apiRoot = "/api/v1/";

function csrfToken() {
    return document.querySelector("input[name=csrfmiddlewaretoken]")?.value;
}

function firstDetail(value) {
    if (typeof value === "string") return value;
    if (value && typeof value === "object") {
        return Object.values(value).map(firstDetail).find(Boolean);
    }
    return "";
}

function apiError(payload, status) {
    if (status === 401) return new Error("Сеанс завершён. Войдите снова.");
    const detail = firstDetail(payload?.details) || firstDetail(payload?.detail);
    return new Error(detail || payload?.message || "Не удалось выполнить запрос. Повторите попытку.");
}

export async function request(path, { method = "GET", data, signal } = {}) {
    const headers = { Accept: "application/json" };
    if (method !== "GET") headers["X-CSRFToken"] = csrfToken();
    if (data !== undefined) headers["Content-Type"] = "application/json";
    let response;
    try {
        response = await fetch(apiRoot + path, {
            method, headers, signal, mode: "same-origin", cache: "no-store",
            body: data === undefined ? undefined : JSON.stringify(data),
        });
    } catch (error) {
        if (error.name === "AbortError") throw error;
        throw new Error("Нет связи с сервером. Повторите попытку.");
    }
    if (response.status === 204) return null;
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload) throw apiError(payload, response.status);
    return payload;
}

export function uploadPhoto(file, onProgress = () => {}) {
    return new Promise((resolve, reject) => {
        if (file.size > 50 * 1024 * 1024) {
            reject(new Error("Размер фотографии превышает 50 МБ."));
            return;
        }
        const formData = new FormData();
        formData.append("file", file);
        const xhr = new XMLHttpRequest();
        xhr.open("POST", apiRoot + "photos/upload/");
        xhr.responseType = "json";
        xhr.timeout = 120000;
        xhr.setRequestHeader("Accept", "application/json");
        xhr.setRequestHeader("X-CSRFToken", csrfToken());
        xhr.upload.onprogress = event => {
            if (event.lengthComputable) onProgress(event.loaded / event.total);
        };
        xhr.onload = () => {
            if (xhr.status >= 200 && xhr.status < 300 && xhr.response) resolve(xhr.response);
            else reject(apiError(xhr.response, xhr.status));
        };
        xhr.onerror = xhr.ontimeout = () => {
            reject(new Error("Загрузка прервалась. Попробуйте снова."));
        };
        xhr.send(formData);
    });
}

const rubles = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });

export function money(value) {
    return rubles.format(Number(value));
}

export function setText(element, value) {
    if (element.textContent !== value) element.textContent = value;
}
