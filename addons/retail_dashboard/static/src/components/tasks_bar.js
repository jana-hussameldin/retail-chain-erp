import { Component, markup, useEffect, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

// The late cards Zaki names first are at most LEAD_NAMED.
const LEAD_NAMED = 2;

/**
 * "My tasks": one button per thing waiting on the person looking, with its
 * count; pressing it opens exactly those rows. Nothing is shown when nothing waits, so the bar
 * itself is the good news.
 *
 * A line above the cards says where to start, the late ones first. The pointer
 * resting on a card has Zaki, in his corner, think it over and say how it is counted, as he does
 * for the figures below («لما اقف على كارت منهم زكي اللي يقول لي بيتحسب
 * ازاي ... زي الكروت اللي موجودة تحت»). The words are the server's
 * (retail.task.board.fetch_task_guides), read once for the cards shown.
 */
export class TasksBar extends Component {
    static template = "retail_dashboard.TasksBar";
    static props = { tasks: Array, big: { type: Boolean, optional: true }, zaki: { type: Object, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ guides: {} });
        useEffect(
            (keys) => {
                this.loadGuides(keys ? keys.split(",") : []);
            },
            () => [this.props.tasks.map((task) => this.guideKey(task)).join(",")]
        );
    }

    get total() {
        return this.props.tasks.reduce((sum, task) => sum + task.count, 0);
    }

    /** {text, task}: where Zaki says to start -- the red cards, else the first in line. */
    get lead() {
        const tasks = this.props.tasks;
        const late = tasks.filter((task) => task.tone === "danger");
        const name = (task) => _t("“%(task)s” (%(count)s)", { task: task.label, count: task.count });
        // What is not late waits, said only when there is something besides the late ones.
        const rest = tasks.length > late.length ? " " + _t("The rest can wait for later today.") : "";
        let text;
        if (!late.length) {
            text = _t("Nothing here is late. Start with %(task)s, the first in line.", { task: name(tasks[0]) });
        } else if (late.length === 1) {
            text = _t("Start with %(task)s: it is late.", { task: name(late[0]) }) + rest;
        } else if (late.length <= LEAD_NAMED) {
            text = _t("Start with %(first)s and %(second)s: those are late.", {
                first: name(late[0]), second: name(late[1]),
            }) + rest;
        } else {
            text = _t("Start with the %(count)s cards in red, %(task)s first: those are late.", {
                count: late.length, task: name(late[0]),
            });
        }
        return { text, task: late[0] || tasks[0] };
    }

    guideKey(task) {
        return task.guide || task.key;
    }

    /** How the card is counted, in the server's words, or "" before they are read. */
    howOf(task) {
        const guide = this.state.guides[this.guideKey(task)];
        return (guide && guide.what) || "";
    }

    zakiKey(task) {
        return "task:" + task.key;
    }

    /** The pointer resting on a card: Zaki reads it, as he reads a figure on the board. */
    rest(task, ev) {
        if (this.props.zaki && ev.pointerType === "mouse") {
            this.props.zaki.rest(this.zakiKey(task), () => this.reading(task));
        }
    }

    leave(task) {
        if (this.props.zaki) {
            this.props.zaki.leave(this.zakiKey(task));
        }
    }

    reading(task) {
        return {
            title: _t("Zaki · %(card)s", { card: task.label }),
            text: this.howOf(task) || _t("A click opens the rows behind this figure."),
            mood: task.tone === "danger" ? "worried" : null,
            offer: task.count ? {
                question: _t("Shall we open them now?"),
                label: _t("Open them"),
                open: () => this.open(task),
            } : null,
        };
    }

    async loadGuides(keys) {
        const missing = keys.filter((key) => !(key in this.state.guides));
        if (missing.length) {
            Object.assign(this.state.guides,
                await this.orm.silent.call("retail.task.board", "fetch_task_guides", [missing]));
        }
    }

    async open(task) {
        const action = await this.orm.call("retail.task.board", "action_open_task", [task.key]);
        // The server's own action, read through orm.call: its help comes as a plain string, which
        // the list shows as raw tags. Loaded by id, Odoo marks it up itself.
        if (action && action.help) {
            action.help = markup(action.help);
        }
        if (action) {
            await this.action.doAction(action);
        }
    }
}
