import { session } from "@web/session";

// What sits outside the views is left out by view_only.scss.
if (session.ar_view_only) {
    document.documentElement.classList.add("o_ar_view_only");
}
