import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * The interview's date and the slots HR may move it to: the date as a small
 * calendar leaf, then the next interview days' times as chips, the one booked filled and those
 * another applicant holds struck through. Choosing one asks the server, which books it under the
 * same lock and rules as the booking itself (action_retail_choose_slot).
 */
export class RetailInterviewSlotsField extends Component {
    static template = "ar_recruitment.InterviewSlots";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
    }

    get board() {
        return this.props.record.data[this.props.name] || { days: [], chosen: false };
    }

    get length() {
        const minutes = this.board.minutes;
        return minutes === 15 ? _t("a quarter of an hour") : _t("%s minutes", minutes);
    }

    slotClass(slot) {
        return {
            o_rc_slot_on: slot.chosen,
            o_rc_slot_taken: slot.taken && !slot.chosen,
        };
    }

    async choose(slot) {
        if (slot.taken || slot.chosen || !this.board.can_choose || this.props.readonly) {
            return;
        }
        const record = this.props.record;
        if (await record.isDirty()) {
            if (!(await record.save())) {
                return;
            }
        }
        await this.orm.call("hr.applicant", "action_retail_choose_slot", [
            [record.resId],
            slot.value,
        ]);
        await record.load();
    }
}

registry.category("fields").add("rc_interview_slots", {
    component: RetailInterviewSlotsField,
    supportedTypes: ["json"],
});
