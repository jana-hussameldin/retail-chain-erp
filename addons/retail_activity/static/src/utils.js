// Formatting shared by the overview and the accounts screen, so a name or a time reads the same
// on both.
const { DateTime } = luxon;

function parse(value) {
    return DateTime.fromSQL(value, { zone: "utc" }).toLocal();
}

export function initials(name) {
    const words = (name || "").trim().split(/\s+/).filter(Boolean);
    return words.slice(0, 2).map((w) => w[0]).join("") || "؟";
}

export function sinceWhen(value) {
    return value ? parse(value).toRelative() : "—";
}

export function timeOnly(value) {
    return value ? parse(value).toFormat("HH:mm") : "—";
}

export function exactWhen(value) {
    // "الثلاثاء 3 نوفمبر، 15:15" -- the day spelled out, the way the rest of the system writes it.
    return value ? parse(value).setLocale("ar").toFormat("cccc d LLLL، HH:mm") : "";
}

export function hours(value) {
    const h = Math.floor(value || 0);
    const m = Math.round(((value || 0) - h) * 60);
    return `${h}:${String(m).padStart(2, "0")}`;
}

// One icon per kind of thing a person did, on every usage screen.
export const KIND_ICONS = {
    login: "fa-sign-in", logout: "fa-sign-out", open: "fa-window-maximize", view: "fa-eye",
    create: "fa-plus", write: "fa-pencil", unlink: "fa-trash", action: "fa-check-square-o",
    upload: "fa-paperclip",
};
