import { Component, onMounted, onWillUnmount, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";

// Zaki's timing, as on the Smart Sales pages. The greeting stays ZAKI_HELLO_MS. A card the pointer
// rests on ZAKI_REST_MS is read after ZAKI_THINK_MS of thinking, and his offer comes
// ZAKI_FOLLOW_UP_MS later, time enough to read him. After ZAKI_CARDS_READ cards, ZAKI_IDLE_MS on
// nothing brings his one question.
const ZAKI_HELLO_MS = 8000;
const ZAKI_REST_MS = 500;
const ZAKI_THINK_MS = 700;
const ZAKI_FOLLOW_UP_MS = 4500;
const ZAKI_CARDS_READ = 3;
const ZAKI_IDLE_MS = 8000;

/**
 * Zaki on the HR board: the same robot as on the Smart Sales pages, with his
 * own place here. He greets the reader by name and analyses nothing on his own. A card the pointer
 * rests on is thought over, then he says how it is counted, his face going with it, and offers to
 * open what it counts; the ring is taken apart on a click. Once several cards have been read and
 * the pointer rests on nothing, he asks, shyly and once, to become one of HR.
 *
 * The board owns the words (what a card is, how it is counted); this owns the timing and the face.
 */
export function useZaki({ name, open }) {
    const state = useState({
        show: false, title: "", text: "", question: "", actions: [], steps: null, footer: "",
        thinking: false, mood: null, scan: null, shy: false, wave: false, spin: false,
    });
    const timers = {};
    const read = { cards: new Set(), asked: false, resting: null };
    const lines = [
        _t("Rest on any figure and I will tell you how it is counted."),
        _t("I love the figures… but I love the people behind them more."),
    ];
    let line = 0;
    const later = (key, ms, fn) => {
        clearTimeout(timers[key]);
        timers[key] = setTimeout(fn, ms);
    };
    const stop = (...keys) => keys.forEach((key) => clearTimeout(timers[key]));

    const zaki = {
        state,
        say(title, text, ms = 6000, extra = {}) {
            Object.assign(state, {
                show: true, title, text, shy: false, thinking: false, mood: extra.mood || null,
                question: extra.question || "", actions: extra.actions || [], steps: extra.steps || null,
                footer: extra.footer || "",
            });
            stop("hide");
            if (ms) {
                later("hide", ms, () => zaki.hide());
            }
        },
        hide() {
            Object.assign(state, { show: false, thinking: false, mood: null, scan: null, steps: null, actions: [] });
        },
        wave() {
            state.wave = true;
            later("wave", 2200, () => (state.wave = false));
        },
        get pinned() {
            return state.show && Boolean(state.steps);
        },
        /** A click on him: a turn, and one of his lines. */
        chat() {
            line = (line + 1) % lines.length;
            state.spin = true;
            later("spin", 800, () => (state.spin = false));
            zaki.say(_t("Zaki"), lines[line], 4500);
        },
        /** The pointer resting on something he can read: `reading` gives what he says of it. */
        rest(key, reading) {
            read.resting = key;
            stop("rest", "think", "followUp", "idle");
            later("rest", ZAKI_REST_MS, () => {
                if (read.resting !== key || zaki.pinned) {
                    return;
                }
                Object.assign(state, { show: true, thinking: true, scan: key, mood: null, text: "",
                                       title: _t("Zaki is reading…"), question: "", actions: [] });
                stop("hide");
                later("think", ZAKI_THINK_MS, () => {
                    if (read.resting !== key) {
                        return;
                    }
                    read.cards.add(key);
                    const said = reading();
                    zaki.say(said.title, said.text, 0, { mood: said.mood });
                    state.scan = null;
                    if (said.offer) {
                        later("followUp", ZAKI_FOLLOW_UP_MS, () => {
                            if (read.resting === key && state.show && !zaki.pinned) {
                                state.question = said.offer.question;
                                state.actions = [{ label: said.offer.label, open: said.offer.open },
                                                 { label: _t("Later") }];
                            }
                        });
                    }
                });
            });
        },
        leave(key) {
            if (read.resting === key) {
                read.resting = null;
            }
            stop("rest", "think", "followUp");
            state.scan = null;
            if (zaki.pinned) {
                return;
            }
            // His question waits a moment, so a pointer moving on to its button does not lose it.
            later("hide", state.actions.length ? 4000 : 1500, () => zaki.hide());
            if (!read.asked && read.cards.size >= ZAKI_CARDS_READ) {
                later("idle", ZAKI_IDLE_MS, () => {
                    if (!read.resting && !zaki.pinned) {
                        read.asked = true;
                        zaki.ask();
                    }
                });
            }
        },
        /** A figure taken apart: each step opens its rows. Stays until closed. */
        explain(title, steps, footer) {
            stop("rest", "think", "followUp", "idle");
            zaki.say(title, "", 0, { steps, footer });
        },
        /** His place in HR: once, shyly, after several cards and with the pointer on nothing. */
        ask() {
            zaki.say(_t("Zaki"), _t(
                "%(name)s… could you open an employee file for me? I would love to be one of you in HR.",
                { name: name() }), 9000);
            state.shy = true;
            zaki.wave();
        },
        answer(action) {
            zaki.hide();
            if (action.open) {
                action.open();
            }
        },
        step(step) {
            if (step.open) {
                zaki.hide();
                step.open();
            }
        },
    };

    onMounted(() => {
        later("hello", 800, () => {
            zaki.say(_t("Zaki"), _t("Hello %(name)s! I am Zaki", { name: name() }), ZAKI_HELLO_MS);
            zaki.wave();
        });
    });
    onWillUnmount(() => Object.values(timers).forEach(clearTimeout));
    return zaki;
}

/** The robot and his bubble, in the corner. His eyes follow the pointer, and he waves when it is near. */
export class Zaki extends Component {
    static template = "retail_dashboard.Zaki";
    static props = { zaki: Object };

    setup() {
        // The state belongs to the board, which says what Zaki reads; this observes it too, or his
        // bubble would never redraw when the board changes what he says.
        this.state = useState(this.props.zaki.state);
        this.root = useRef("root");
        const onMove = (ev) => {
            if (this.frame) {
                return;
            }
            this.frame = requestAnimationFrame(() => {
                this.frame = null;
                this.follow(ev.clientX, ev.clientY);
            });
        };
        onMounted(() => document.addEventListener("mousemove", onMove));
        onWillUnmount(() => {
            document.removeEventListener("mousemove", onMove);
            cancelAnimationFrame(this.frame);
        });
    }

    follow(x, y) {
        const el = this.root.el;
        const bot = el && el.querySelector(".rc_zaki_bot");
        if (!bot) {
            return;
        }
        const box = bot.getBoundingClientRect();
        const dx = x - (box.left + box.width / 2);
        const dy = y - (box.top + box.height * 0.45);
        bot.querySelector(".rc_zaki_eyes").setAttribute("transform",
            `translate(${Math.max(-2.2, Math.min(2.2, dx / 60))} ${Math.max(-1.6, Math.min(1.6, dy / 60))})`);
        bot.style.setProperty("--rc-zaki-tilt", `${Math.max(-8, Math.min(8, dx / 40))}deg`);
        el.classList.toggle("rc_zaki_near", Math.hypot(dx, dy) < 220);
    }
}
