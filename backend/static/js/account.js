import { request, setText } from "./api.js";

const registration = document.querySelector("[data-registration]");
if (registration) {
    const consent = registration.elements.namedItem("pdn_consent");
    const submit = registration.querySelector("[type=submit]");
    const update = () => { submit.disabled = !consent.checked; };
    consent.addEventListener("change", update);
    window.addEventListener("pageshow", update);
    update();
}

const telegram = document.querySelector("[data-telegram]");
if (telegram) {
    telegram.addEventListener("submit", async event => {
        event.preventDefault();
        const button = telegram.querySelector("button");
        const message = document.querySelector("[data-telegram-message]");
        const link = document.querySelector("[data-telegram-link]");
        button.disabled = true;
        link.hidden = true;
        setText(message, "");
        try {
            const response = await request("notifications/telegram/bind-link/", { method: "POST" });
            const destination = new URL(response.binding_link);
            if (destination.origin !== "https://t.me") {
                throw new Error("Не удалось получить ссылку Telegram.");
            }
            link.href = destination.href;
            link.hidden = false;
            setText(message, "Нажмите «Запустить» в Telegram. Ссылка действует 15 минут.");
            link.focus();
        } catch (error) {
            setText(message, error.message);
        } finally {
            button.disabled = false;
        }
    });
}
