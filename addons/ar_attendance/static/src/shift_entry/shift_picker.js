import { Component, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";

/**
 * The shift and the day off of whoever has none, for one person or several at once (owner,
 *. Opened from a case on the shift entry screen
 * with its person ticked; the others still without a shift are listed beside them.
 */
export class ShiftPickerDialog extends Component {
    static template = "ar_attendance.ShiftPickerDialog";
    static components = { Dialog };
    static props = {
        people: Array, picked: Array, families: Array, days: Array,
        onSave: Function, close: Function,
    };

    setup() {
        this.state = useState({ picked: [...this.props.picked], shift: "", rest: -1, saving: false });
    }

    get everybody() {
        return this.state.picked.length === this.props.people.length;
    }

    get saveText() {
        return _t("Save for %(count)s", { count: this.state.picked.length });
    }

    toggle(id) {
        const picked = this.state.picked;
        this.state.picked = picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id];
    }

    toggleAll() {
        this.state.picked = this.everybody ? [] : this.props.people.map((p) => p.id);
    }

    setRest(index) {
        this.state.rest = this.state.rest === index ? -1 : index;
    }

    async save() {
        this.state.saving = true;
        try {
            await this.props.onSave(this.state.picked, parseInt(this.state.shift), this.state.rest);
        } finally {
            this.props.close();
        }
    }
}
