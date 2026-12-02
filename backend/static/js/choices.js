const choices = new WeakMap();
let nextId = 0;
let opened;

function element(tag, className) {
    const result = document.createElement(tag);
    result.className = className;
    return result;
}

function labelOption(container, option) {
    const title = element("span", "choice-title");
    title.textContent = option?.dataset.title || option?.textContent || "Нет вариантов";
    container.replaceChildren(title);
    if (option?.dataset.detail) {
        const detail = element("span", "choice-detail");
        detail.textContent = option.dataset.detail;
        container.append(detail);
    }
}

function mountChoice(select) {
    const id = "choice-" + ++nextId;
    const label = select.parentElement.querySelector("label");
    const wrapper = element("div", "choice");
    const trigger = element("button", "choice-trigger");
    const value = element("span", "choice-value");
    const menu = element("div", "choice-menu");
    select.id ||= id + "-input";
    label.id ||= id + "-label";
    label.htmlFor = id;
    trigger.id = id;
    trigger.type = "button";
    trigger.setAttribute("role", "combobox");
    trigger.setAttribute("aria-labelledby", label.id);
    trigger.setAttribute("aria-controls", id + "-menu");
    trigger.setAttribute("aria-expanded", "false");
    value.id = id + "-value";
    trigger.setAttribute("aria-describedby", value.id);
    if (select.required) trigger.setAttribute("aria-required", "true");
    menu.id = id + "-menu";
    menu.setAttribute("role", "listbox");
    menu.setAttribute("aria-labelledby", label.id);
    menu.hidden = true;
    trigger.append(value);
    select.before(wrapper);
    wrapper.append(select, trigger, menu);
    select.hidden = true;

    let active = 0;
    let options = [];
    let typed = "";
    let lastKeyAt = 0;

    function close() {
        menu.hidden = true;
        wrapper.classList.remove("choice-open");
        trigger.setAttribute("aria-expanded", "false");
        trigger.removeAttribute("aria-activedescendant");
        if (opened?.wrapper === wrapper) opened = undefined;
    }

    function focusOption(index) {
        if (!options.length) return;
        menu.children[active]?.classList.remove("choice-active");
        active = Math.max(0, Math.min(options.length - 1, index));
        const item = menu.children[active];
        item.classList.add("choice-active");
        trigger.setAttribute("aria-activedescendant", item.id);
        const viewport = menu.getBoundingClientRect();
        const itemBox = item.getBoundingClientRect();
        if (itemBox.top < viewport.top) menu.scrollTop += itemBox.top - viewport.top - 4;
        if (itemBox.bottom > viewport.bottom) menu.scrollTop += itemBox.bottom - viewport.bottom + 4;
    }

    function expand() {
        if (trigger.matches(":disabled")) return;
        opened?.close();
        options = Array.from(select.options).filter(option => !option.disabled && !option.hidden);
        const items = options.map((option, index) => {
            const item = element("div", "choice-option");
            item.id = `${id}-${index}`;
            item.dataset.index = index;
            item.setAttribute("role", "option");
            item.setAttribute("aria-selected", String(option.selected));
            labelOption(item, option);
            return item;
        });
        menu.replaceChildren(...items);
        menu.scrollTop = 0;
        const rect = trigger.getBoundingClientRect();
        const below = window.innerHeight - rect.bottom - 12;
        const above = rect.top - 12;
        const upward = below < 190 && above > below;
        menu.classList.toggle("choice-upward", upward);
        menu.style.setProperty("--choice-space", Math.max(36, upward ? above : below) + "px");
        menu.hidden = false;
        wrapper.classList.add("choice-open");
        trigger.setAttribute("aria-expanded", "true");
        typed = "";
        opened = { wrapper, close };
        focusOption(options.findIndex(option => option.selected));
    }

    function choose(index) {
        const option = options[index];
        close();
        if (!option || select.value === option.value) return;
        select.value = option.value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function refresh() {
        labelOption(value, select.selectedOptions[0]);
        trigger.disabled = select.disabled || !select.querySelector("option:not([disabled]):not([hidden])");
        if (select.validity.valid) trigger.removeAttribute("aria-invalid");
        if (trigger.matches(":disabled") || wrapper.closest("[hidden]") ||
            (!menu.hidden && options.some(option => !select.contains(option)))) close();
    }

    trigger.addEventListener("click", () => {
        trigger.focus({ preventScroll: true });
        if (menu.hidden) expand();
        else close();
    });
    trigger.addEventListener("blur", event => { if (event.relatedTarget) close(); });
    menu.addEventListener("mousedown", event => event.preventDefault());
    menu.addEventListener("click", event => {
        const item = event.target.closest("[role=option]");
        if (item) choose(Number(item.dataset.index));
    });
    trigger.addEventListener("keydown", event => {
        const key = event.key;
        if (key === "Tab" && !menu.hidden) { choose(active); return; }
        if (key === "Escape" && !menu.hidden) { event.preventDefault(); close(); return; }
        if ((key === "Enter" || key === " ") && !menu.hidden) {
            event.preventDefault();
            choose(active);
            return;
        }
        const movement = { ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10 }[key];
        if (movement || key === "Home" || key === "End") {
            event.preventDefault();
            const wasClosed = menu.hidden;
            if (wasClosed) expand();
            if (key === "Home") focusOption(0);
            else if (key === "End") focusOption(options.length - 1);
            else if (!wasClosed) focusOption(active + movement);
        } else if (key.length === 1 && key !== " " && !event.ctrlKey && !event.metaKey && !event.altKey) {
            if (menu.hidden) expand();
            const now = Date.now();
            typed = (now - lastKeyAt > 650 ? "" : typed) + key.toLocaleLowerCase();
            lastKeyAt = now;
            const index = options.findIndex(option => option.textContent.toLocaleLowerCase().startsWith(typed));
            if (index >= 0) focusOption(index);
        }
    });
    select.addEventListener("change", refresh);
    select.addEventListener("invalid", event => {
        event.preventDefault();
        trigger.setAttribute("aria-invalid", "true");
    });
    return refresh;
}

export function syncChoices(root) {
    root.querySelectorAll("select[data-choice]").forEach(select => {
        if (!choices.has(select)) choices.set(select, mountChoice(select));
        choices.get(select)();
    });
}

document.addEventListener("pointerdown", event => {
    if (opened && !opened.wrapper.contains(event.target)) opened.close();
});
window.addEventListener("resize", () => opened?.close());
