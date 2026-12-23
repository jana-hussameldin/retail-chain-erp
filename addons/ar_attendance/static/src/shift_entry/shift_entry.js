import { Component, onPatched, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { ShiftHistoryDialog } from "../shift_history/shift_history";
import { ShiftPickerDialog } from "./shift_picker";

const KEYS = ["sat", "sun", "mon", "tue", "wed", "thu", "fri"];
const ICONS = {
    short: "fa-user-times", away: "fa-plane", overlap: "fa-exchange", unusual: "fa-refresh",
    unassigned: "fa-user-plus", leaving: "fa-sign-out",
};
// A change is kept a moment after the last press, so a run of presses is one call.
const SAVE_AFTER_MS = 500;
// What a day's list says for the day off, and for nothing on that day.
const REST = "rest";
const NONE = "none";

/** A day's other shifts as a list, whatever an older draft kept. */
function othersOf(value) {
    return Array.isArray(value) ? [...value] : value ? [value] : [];
}

function sameShifts(a, b) {
    return [...a].sort().join() === [...b].sort().join();
}

/**
 * Enter a branch's week (wizards/retail_shift_entry.py) as a draft HR approves
 *.
 *
 * One line a person (the screen of ticking names and registering them was found
 * crowded): their shift for the week and their day off, two presses, the week made from last week
 * so only what changed is touched. A day that differs -- another shift, a second day off, nothing
 * -- is set inside the person's line, behind «Another day?». Every change is kept on the server
 * as it is made, and the server answers with what it means: what needs a look, the coverage of
 * each shift and what changed against last week, both folded until asked for. Nothing reaches
 * the roster before «Approve the week».
 */
export class RetailShiftEntry extends Component {
    static template = "ar_attendance.ShiftEntry";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.action = useService("action");
        this.state = useState({
            data: null, loading: true, saving: false, people: [], review: null, search: "",
            // One week by default: «Permanent» only when picked, and confirmed, so no week repeats
            // that nobody chose to repeat.
            reason: "", period: "week", until: "", view: "work",
            onlyLook: false, showCases: false, focus: null, open: {}, pending: {}, kept: false,
            written: false, failed: false,
        });
        this.timer = null;
        this.people = useRef("people");
        this.toPeople = false;
        this.sending = Promise.resolve();
        const params = (this.props.action && this.props.action.params) || {};
        // Not awaited: the screen opens on its skeleton, and says so when it cannot be read.
        onWillStart(() => {
            this.load(params.department_id || false, params.week_start || false);
        });
        onWillUnmount(() => this.flush());
        onPatched(() => {
            if (this.toPeople) {
                this.toPeople = false;
                this.people.el?.scrollIntoView({ block: "start" });
            }
        });
    }

    async load(departmentId = false, weekStart = false) {
        this.state.loading = true;
        this.state.failed = false;
        this.retry = () => this.load(departmentId, weekStart);
        try {
            this.show(await this.orm.call(
                "retail.shift.entry", "retail_shift_entry", [departmentId, weekStart]
            ));
        } catch (error) {
            this.state.failed = true;
            throw error;
        }
    }

    /** Put a payload on the screen. */
    show(data) {
        this.state.data = data;
        // Each day [shift, rest, supervisor, other shifts]: as many others as HR gives, the scans
        // picking among them; missing, or one id, from a draft kept before the list.
        this.state.people = data.people.map((person) => {
            const days = person.days.map(([shift, rest, supervises, others]) =>
                [shift, rest, supervises, othersOf(others)]);
            return { ...person, days, other_ids: this.othersOfWeek(person.shift_id, days) };
        });
        this.state.review = data.review;
        this.state.pending = {};
        this.state.open = {};
        this.state.search = "";
        this.state.focus = null;
        this.state.reason = "";
        this.state.written = false;
        this.state.view = data.ask_same ? "ask" : "work";
        this.state.onlyLook = false;
        this.state.showCases = false;
        this.state.kept = false;
        this.state.loading = false;
    }

    // ------------------------------------------------------------------ what is shown

    info(id) {
        return (id && this.state.data.shift_info[id]) || null;
    }

    shiftName(id) {
        const shift = this.info(id);
        return shift ? `${shift.label} ${shift.hours}` : "";
    }

    get canEdit() {
        return this.state.data.can_edit;
    }

    /** A week under way: a draft, or an approved week somebody is changing again. */
    get reviewing() {
        const data = this.state.data;
        return data.can_edit && (data.state !== "approved" || Boolean(data.draft) || this.state.kept);
    }

    get review() {
        return this.state.review || { coverage: [], exceptions: [], counts: {}, open: 0, diff: {} };
    }

    get openCases() {
        return this.review.exceptions.filter((e) => !e.done);
    }

    get doneCases() {
        return this.review.exceptions.filter((e) => e.done);
    }

    caseIcon(item) {
        return `fa ${ICONS[item.kind]}`;
    }

    get doneTitle() {
        return _t("Looked at (%(count)s)", { count: this.doneCases.length });
    }

    /** The shifts in the list, under their family: morning, split, evening, night. */
    get families() {
        const families = [];
        for (const shift of this.state.data.shifts) {
            let family = families.find((f) => f.label === shift.label);
            if (!family) {
                family = { label: shift.label, shifts: [] };
                families.push(family);
            }
            family.shifts.push(shift);
        }
        return families;
    }

    /** A shift the list does not offer (one no longer shown), kept as the day has it. */
    hiddenShift(id) {
        return Boolean(id) && !this.state.data.shifts.some((s) => s.id === id);
    }

    /** Somebody the week still waits on: no shift, or no day off. */
    missing(person) {
        return person.editable && person.employed.some(Boolean) && (!person.shift_id || !person.rest_day);
    }

    get missingPeople() {
        return this.state.people.filter((p) => this.missing(p));
    }

    get lookIds() {
        return new Set(this.openCases.flatMap((e) => e.employee_ids));
    }

    needsLook(person) {
        return this.missing(person) || this.lookIds.has(person.id);
    }

    /** Whom the list shows: by the search, the case picked, or only those needing a look. */
    get shown() {
        const words = this.state.search.trim().toLowerCase().split(/\s+/).filter(Boolean);
        let people = this.state.people;
        if (this.state.focus) {
            people = people.filter((p) => this.state.focus.includes(p.id));
        } else if (this.state.onlyLook) {
            people = people.filter((p) => this.needsLook(p));
        }
        return people.filter((p) => {
            const text = `${p.name} ${p.job}`.toLowerCase();
            return words.every((word) => text.includes(word));
        });
    }

    /** The other shifts most of the week's days on its shift carry. */
    othersOfWeek(shiftId, days) {
        const counts = {};
        const lists = {};
        for (const [shift, rest, _s, others] of days) {
            if (!rest && shift === shiftId) {
                const key = [...others].sort().join();
                counts[key] = (counts[key] || 0) + 1;
                lists[key] = others;
            }
        }
        const main = Object.keys(counts).sort((a, b) => counts[b] - counts[a])[0];
        return main ? [...lists[main]] : [];
    }

    /** The shifts a list may still add: every shown one but the first and those already in. */
    addable(first, others) {
        return this.state.data.shifts.filter((s) => s.id !== first && !others.includes(s.id));
    }

    restIndex(person) {
        return person.rest_day ? KEYS.indexOf(person.rest_day) : -1;
    }

    /** The days that differ from the person's week: another shift, another day off, nothing. */
    otherDays(person) {
        const rest = this.restIndex(person);
        const days = [];
        person.days.forEach(([shift, isRest, _s, others], index) => {
            if (!person.employed[index]) {
                return;
            }
            const usual = index === rest ? isRest
                : !isRest && shift === person.shift_id && sameShifts(others, person.other_ids);
            if (!usual && (person.shift_id || person.rest_day)) {
                days.push(index);
            }
        });
        return days;
    }

    dayText(person, index) {
        const [shift, isRest, _s, others] = person.days[index];
        if (isRest || !shift) {
            return isRest ? _t("day off") : _t("nothing");
        }
        return others.reduce((text, other) =>
            _t("%(first)s or %(second)s", { first: text, second: this.shiftName(other) }),
            this.shiftName(shift));
    }

    /** The line under a name: what is missing, or the days that differ. */
    note(person) {
        if (!person.employed.some(Boolean)) {
            return "";
        }
        if (person.editable && !person.shift_id) {
            return _t("No shift yet");
        }
        if (person.editable && !person.rest_day) {
            return _t("No day off yet");
        }
        return this.otherDays(person).map(
            (index) => `${this.state.data.days[index].name}: ${this.dayText(person, index)}`
        ).join(" · ");
    }

    otherLabel(person) {
        if (this.state.open[person.id]) {
            return _t("Close the days");
        }
        const count = this.otherDays(person).length;
        return count ? _t("Other days (%(count)s)", { count }) : _t("Another day?");
    }

    dayValue(person, index) {
        const [shift, isRest] = person.days[index];
        return isRest ? REST : shift ? "shift" : NONE;
    }

    awayText(person, index) {
        const away = person.away[index];
        return away === "leave" ? _t("on leave") : away === "mission" ? _t("on an errand") : "";
    }

    lockTitle(person) {
        return person.editable ? "" : _t("Already entered: HR or operations change it");
    }

    /** Last week, where it differs from this week or the person is new. */
    lastTag(person) {
        if (!person.last_shift_id) {
            return _t("new this week");
        }
        const changed = person.shift_id !== person.last_shift_id
            || (person.rest_day && person.last_rest_day && person.rest_day !== person.last_rest_day);
        if (!changed) {
            return "";
        }
        const day = this.state.data.days.find((d) => d.key === person.last_rest_day);
        return _t("last week: %s", [this.shiftName(person.last_shift_id), day && day.name]
            .filter(Boolean).join(" · "));
    }

    /** Whom «Approve» writes: everybody the screen may change who has a day on the plan. */
    get plan() {
        const plan = {};
        for (const p of this.state.people) {
            if (p.editable && p.days.some(([shift, rest]) => shift || rest)) {
                plan[p.id] = p.days;
            }
        }
        return plan;
    }

    get planCount() {
        return Object.keys(this.plan).length;
    }

    get diffGroups() {
        const diff = this.review.diff || {};
        return [
            { key: "added", label: _t("Added"), cls: "o_rc_se_plus" },
            { key: "removed", label: _t("Taken off"), cls: "o_rc_se_minus" },
            { key: "moved", label: _t("Moved between shifts"), cls: "" },
            { key: "rest", label: _t("Day off changed"), cls: "" },
            { key: "times", label: _t("Times changed"), cls: "" },
        ].map((group) => ({ ...group, items: diff[group.key] || [] })).filter((g) => g.items.length);
    }

    get diffCount() {
        return this.diffGroups.reduce((total, group) => total + group.items.length, 0);
    }

    get compareTitle() {
        return this.diffCount
            ? _t("Against last week: %(count)s changes", { count: this.diffCount })
            : _t("Against last week: nothing changes");
    }

    diffLine(item) {
        const change = item.before ? `${item.name}: ${item.before} ← ${item.after}` : item.name;
        return item.note ? `${change} — ${item.note}` : change;
    }

    cellText(cell) {
        if (cell.state === "same") {
            return "=";
        }
        const delta = cell.now - cell.last;
        const sign = delta > 0 ? `▲${delta}` : delta < 0 ? `▼${-delta}` : "=";
        return cell.away ? _t("%(change)s · %(count)s away", { change: sign, count: cell.away }) : sign;
    }

    // Whole sentences, each one term, the figures in them: a sentence cut around its figures in
    // the template reaches the translations in pieces nobody can translate.

    get lastWeekSummary() {
        const counts = {};
        for (const p of this.state.people) {
            if (p.last_shift_id) {
                counts[p.last_shift_id] = (counts[p.last_shift_id] || 0) + 1;
            }
        }
        const shifts = this.state.data.shifts.filter((s) => counts[s.id])
            .map((s) => `${s.label} ${counts[s.id]}`);
        return _t("Last week: %(shifts)s, each with their own day off.", { shifts: shifts.join(" · ") });
    }

    get sameCountText() {
        return _t("%(count)s people, each on the same shift and day off, day by day",
                  { count: this.state.data.same_count });
    }

    get casesTitle() {
        return _t("%(count)s need a look", { count: this.openCases.length });
    }

    get onlyLookText() {
        const count = this.state.people.filter((p) => this.needsLook(p)).length;
        return _t("Only those needing a look (%(count)s)", { count });
    }

    get focusText() {
        return _t("Showing %(count)s from a case", { count: this.state.focus.length });
    }

    get waitingText() {
        const count = this.missingPeople.length;
        return count
            ? _t("%(count)s still without a shift or a day off", { count })
            : _t("Everybody has a shift and a day off");
    }

    get approveText() {
        return this.state.data.state === "approved"
            ? _t("Approve the changes (%(count)s)", { count: this.planCount })
            : _t("Approve the week (%(count)s)", { count: this.planCount });
    }

    get draftText() {
        const draft = this.state.data.draft;
        if (this.state.kept) {
            return _t("Kept just now. Nothing is on the roster until it is approved.");
        }
        return draft && draft.by
            ? _t("Kept on %(on)s by %(by)s. Nothing is on the roster until it is approved.", draft)
            : _t("Every change is kept as you make it. Nothing is on the roster until it is approved.");
    }

    get stampText() {
        const stamp = this.state.data.stamp;
        return stamp.repeat
            ? _t("Written by itself from the week before on %(on)s.", stamp)
            : _t("Approved by %(by)s on %(on)s.", stamp);
    }

    // ------------------------------------------------------------------ the question

    async start(answer) {
        const data = this.state.data;
        this.state.saving = true;
        try {
            const fresh = await this.orm.call(
                "retail.shift.entry", "retail_shift_entry_start",
                [data.department_id, data.week_start]
            );
            this.show(fresh);
            this.state.onlyLook = answer === "same" && Boolean(fresh.review.open);
        } finally {
            this.state.saving = false;
        }
    }

    async setRepeat(repeats) {
        const data = this.state.data;
        data.repeats = await this.orm.call(
            "retail.shift.entry", "retail_shift_entry_repeat", [data.department_id, repeats]);
        this.notification.add(repeats
            ? _t("The roster will repeat itself every week until you change it.")
            : _t("The roster no longer repeats itself."), { type: "info" });
    }

    // ------------------------------------------------------------------ the exceptions

    /** Somebody with no shift: the picker. Any other case: its people, their days open; for who
     * covers, the whole branch. */
    act(item) {
        if (item.kind === "unassigned") {
            this.pickShift(item);
            return;
        }
        // The people are under the cases: left open and unscrolled, the press looks like it did
        // nothing.
        this.state.showCases = false;
        this.state.search = "";
        this.toPeople = true;
        if (item.kind === "short" || item.kind === "away") {
            this.state.focus = null;
            this.state.onlyLook = false;
            return;
        }
        this.state.focus = [...item.employee_ids];
        for (const id of item.employee_ids) {
            this.state.open[id] = true;
        }
    }

    pickShift(item) {
        const waiting = new Set(this.openCases.filter((e) => e.kind === "unassigned")
            .flatMap((e) => e.employee_ids));
        this.dialog.add(ShiftPickerDialog, {
            people: this.state.people.filter((p) => waiting.has(p.id))
                .map((p) => ({ id: p.id, name: p.name, job: p.job })),
            picked: [...item.employee_ids],
            families: this.families,
            days: this.state.data.days,
            onSave: (ids, shift, rest) => this.giveShift(ids, shift, rest),
        });
    }

    /** The shift on every day that has nothing, and the day off; a day already set stays. */
    async giveShift(ids, shift, rest) {
        const data = this.state.data;
        const people = this.state.people.filter((p) => ids.includes(p.id) && this.editable(p));
        for (const person of people) {
            person.days.forEach((day, index) => {
                if (person.employed[index] && !day[0] && !day[1]) {
                    person.days[index] = [shift, false, false, []];
                }
            });
            this.changed(person);
            if (rest >= 0 && !person.days[rest][1]) {
                this.setRest(person, rest);
            }
        }
        try {
            await this.flush();
        } catch (error) {
            // Refused: the screen goes back to what the roster really says.
            await this.load(data.department_id, data.week_start);
            throw error;
        }
        this.notification.add(data.writes_directly
            ? _t("On the roster for %(count)s.", { count: people.length })
            : _t("Kept for %(count)s. On the roster once the week is approved.", { count: people.length }),
            { type: "success" });
    }

    ackLabel(item) {
        return item.kind === "unassigned" ? _t("Leave without a shift") : _t("Fine as it is");
    }

    actLabel(item) {
        return {
            short: _t("Pick who covers"), away: _t("Pick who covers"), overlap: _t("Change that day"),
            unassigned: _t("Pick their shift"), unusual: _t("Show them"), leaving: _t("Show them"),
        }[item.kind] || "";
    }

    clearFocus() {
        this.state.focus = null;
    }

    async acknowledge(item, done = true) {
        const data = this.state.data;
        await this.flush();
        this.state.review = await this.orm.call(
            "retail.shift.entry", "retail_shift_entry_acknowledge",
            [data.department_id, data.week_start, item.key], { done });
    }

    // ------------------------------------------------------------------ one person's week

    editable(person) {
        return this.canEdit && person.editable;
    }

    toggleDays(person) {
        this.state.open[person.id] = !this.state.open[person.id];
    }

    // ------------------------------------------------------------------ taking a shift off

    /** A shift given by mistake can be taken off while the week waits for its approval (owner,
     * ): never where a change goes straight on the roster. */
    canRemove(person) {
        return this.editable(person) && !this.state.data.writes_directly;
    }

    hasAnything(person) {
        return person.days.some(([shift, isRest]) => shift || isRest);
    }

    /** The week's shift off every day it is on; the day off and a day on another shift stay. */
    removeShift(person) {
        const old = person.shift_id;
        if (!this.canRemove(person) || !old) {
            return;
        }
        person.days.forEach((day, index) => {
            if (!day[1] && day[0] === old) {
                person.days[index] = [false, false, false, []];
            }
        });
        this.changed(person);
    }

    /** One day's shift off, the rest of the week as it is. */
    removeDayShift(person, index) {
        if (!this.canRemove(person) || !person.days[index][0]) {
            return;
        }
        person.days[index] = [false, false, false, []];
        this.changed(person);
    }

    /** The whole week emptied, shifts and day off, once it is confirmed. */
    clearWeek(person) {
        if (!this.canRemove(person) || !this.hasAnything(person)) {
            return;
        }
        this.dialog.add(ConfirmationDialog, {
            title: _t("Cancel all of %(name)s's shifts?", { name: person.name }),
            // One literal: the translation export reads a _t of a single string only.
            body: _t("This clears every shift of %(name)s's week, Saturday to Friday, the other shifts and the day off, and leaves the line empty. To take off one shift only, use the × beside it.", { name: person.name }),
            confirmLabel: _t("Yes, clear everything"),
            cancelLabel: _t("No, go back"),
            confirm: () => {
                person.days = person.days.map(() => [false, false, false, []]);
                this.changed(person);
            },
            cancel: () => {},
        });
    }

    /** The week's shift: every day that was on the old one, or on nothing, moves to it. */
    setShift(person, ev) {
        const tool = parseInt(ev.target.value);
        if (!this.editable(person) || !tool) {
            return;
        }
        const old = person.shift_id;
        person.days.forEach((day, index) => {
            if (person.employed[index] && !day[1] && (!day[0] || day[0] === old)) {
                person.days[index] = [tool, false, day[0] === tool && day[2],
                                      day[3].filter((other) => other !== tool)];
            }
        });
        this.changed(person);
    }

    /** The week's other shifts: every day on the week's shift with the old list takes the new. */
    setOthers(person, others) {
        if (!this.editable(person) || !person.shift_id) {
            return;
        }
        const old = person.other_ids;
        person.days.forEach((day, index) => {
            if (person.employed[index] && !day[1] && day[0] === person.shift_id
                    && sameShifts(day[3], old)) {
                person.days[index] = [day[0], false, day[2],
                                      others.filter((other) => other !== day[0])];
            }
        });
        this.changed(person);
    }

    addOther(person, ev) {
        const other = parseInt(ev.target.value);
        ev.target.value = "";
        if (other) {
            this.setOthers(person, [...person.other_ids, other]);
        }
    }

    removeOther(person, other) {
        this.setOthers(person, person.other_ids.filter((id) => id !== other));
    }

    /** One day's other shifts on their own. */
    setDayOthers(person, index, others) {
        const day = person.days[index];
        if (!this.editable(person) || day[1] || !day[0]) {
            return;
        }
        person.days[index] = [day[0], false, day[2], others.filter((other) => other !== day[0])];
        this.changed(person);
    }

    addDayOther(person, index, ev) {
        const other = parseInt(ev.target.value);
        ev.target.value = "";
        if (other) {
            this.setDayOthers(person, index, [...person.days[index][3], other]);
        }
    }

    removeDayOther(person, index, other) {
        this.setDayOthers(person, index, person.days[index][3].filter((id) => id !== other));
    }

    /** One day off a week: the old one goes back to the week's shift; pressed again, none. */
    setRest(person, index) {
        if (!this.editable(person) || !person.employed[index]) {
            return;
        }
        const back = [person.shift_id || false, false, false,
                      person.shift_id ? [...person.other_ids] : []];
        if (person.days[index][1]) {
            person.days[index] = back;
        } else {
            person.days.forEach((day, other) => {
                if (day[1]) {
                    person.days[other] = [back[0], false, false, [...back[3]]];
                }
            });
            person.days[index] = [false, true, false, []];
        }
        this.changed(person);
    }

    /** One day on its own: another shift, a second day off, or nothing. */
    setDay(person, index, ev) {
        if (!this.editable(person)) {
            return;
        }
        const value = ev.target.value;
        const day = person.days[index];
        if (value === REST) {
            person.days[index] = [false, true, false, []];
        } else if (value === NONE) {
            person.days[index] = [false, false, false, []];
        } else {
            const shift = parseInt(value);
            const others = day[0] ? day[3] : person.other_ids;
            person.days[index] = [shift, false, day[0] === shift && day[2],
                                  others.filter((other) => other !== shift)];
        }
        this.changed(person);
    }

    changed(person) {
        this.refresh(person);
        this.keep([person]);
    }

    /** The week's shift and day off, as the line says them, from the seven days. */
    refresh(person) {
        const counts = {};
        let rest = false;
        person.days.forEach(([shift, isRest], index) => {
            if (isRest) {
                rest = rest || KEYS[index];
            } else if (shift) {
                counts[shift] = (counts[shift] || 0) + 1;
            }
        });
        const main = Object.keys(counts).sort((a, b) => counts[b] - counts[a])[0];
        person.shift_id = main ? parseInt(main) : false;
        person.other_ids = this.othersOfWeek(person.shift_id, person.days);
        person.rest_day = rest;
    }

    // ------------------------------------------------------------------ keeping the draft

    keep(people) {
        for (const person of people) {
            this.state.pending[person.id] = true;
        }
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.flush(), SAVE_AFTER_MS);
    }

    /** Send whom the draft changed for; the review that comes back replaces the old one. One
     * call at a time: a reply overtaking a later one would put an older review on screen. */
    flush() {
        clearTimeout(this.timer);
        const send = () => this.send();
        this.sending = this.sending.then(send, send);
        return this.sending;
    }

    async send() {
        const ids = Object.keys(this.state.pending);
        if (!ids.length || !this.canEdit) {
            return;
        }
        const sent = this.state.pending;
        this.state.pending = {};
        try {
            await this.sendPeople(ids);
        } catch (error) {
            // Kept for the next change or the next try: dropped here, it looked saved.
            this.state.pending = { ...sent, ...this.state.pending };
            this.state.written = false;
            this.state.kept = false;
            throw error;
        }
    }

    async sendPeople(ids) {
        const plan = {};
        for (const person of this.state.people.filter((p) => ids.includes(String(p.id)))) {
            plan[person.id] = person.days;
        }
        const data = this.state.data;
        if (data.writes_directly) {
            // HR on a started or past week: on the roster as it is made, no approval.
            this.state.review = await this.orm.call(
                "retail.shift.entry", "retail_shift_entry_write",
                [data.department_id, data.week_start, plan]
            );
            this.state.written = true;
            return;
        }
        this.state.review = await this.orm.call(
            "retail.shift.entry", "retail_shift_entry_draft",
            [data.department_id, data.week_start, plan]
        );
        if (data.state === "new" || data.state === "entered") {
            data.state = "draft";
        }
        this.state.kept = true;
    }

    // ------------------------------------------------------------------ the header

    /** The week as a grid, on this branch and week. */
    openGrid() {
        this.leave(() => this.action.doAction({
            type: "ir.actions.client",
            tag: "retail_roster_board",
            name: _t("Week Grid"),
            params: { department_id: this.state.data.department_id, week_start: this.state.data.week_start },
        }));
    }

    openList() {
        this.leave(() => this.action.doAction("ar_attendance.action_shift_roster"));
    }

    openHistory(person) {
        this.dialog.add(ShiftHistoryDialog, { employeeId: person.id });
    }

    selectBranch(ev) {
        const value = parseInt(ev.target.value);
        this.leave(() => this.load(value, this.state.data.week_start));
    }

    shiftWeek(days) {
        this.leave(() => {
            const start = new Date(this.state.data.week_start + "T00:00:00Z");
            start.setUTCDate(start.getUTCDate() + days);
            this.load(this.state.data.department_id, start.toISOString().slice(0, 10));
        });
    }

    async leave(go) {
        // The draft is kept on the server, so leaving loses nothing once it is sent.
        await this.flush();
        go();
    }

    repeatUntil() {
        const period = this.state.period;
        if (period === "week" || period === "always") {
            return false;
        }
        if (period === "until") {
            return this.state.until || false;
        }
        const end = new Date(this.state.data.week_start + "T00:00:00Z");
        end.setUTCDate(end.getUTCDate() + 7 * parseInt(period) - 1);
        return end.toISOString().slice(0, 10);
    }

    // ------------------------------------------------------------------ approving

    async approve() {
        const data = this.state.data;
        if (data.locked && !data.writes_directly && !this.state.reason.trim()) {
            this.notification.add(_t("This week has started: say why it is being changed."),
                                  { type: "warning" });
            return;
        }
        const permanent = !data.repeats && this.state.period === "always";
        // One term, whole: the export reads only a literal inside _t.
        const repeatQuestion = _t("This week will repeat every week, as it is, until it is stopped. Repeat it?");
        if (permanent && !window.confirm(repeatQuestion)) {
            return;
        }
        const open = this.openCases.length;
        if (open && !window.confirm(_t("%(count)s cases still need a look. Approve the week anyway?",
                                       { count: open }))) {
            return;
        }
        this.state.saving = true;
        try {
            await this.flush();
            const message = await this.orm.call(
                "retail.shift.entry", "retail_shift_entry_approve",
                [data.department_id, data.week_start, this.plan],
                {
                    repeat: permanent,
                    repeat_until: this.repeatUntil(),
                    reason: this.state.reason || false,
                }
            );
            this.notification.add(message, { title: _t("Week approved"), type: "success" });
            await this.load(data.department_id, data.week_start);
        } finally {
            this.state.saving = false;
        }
    }
}

registry.category("actions").add("retail_shift_entry", RetailShiftEntry);
