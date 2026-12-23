import { onMounted, onWillUnmount } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PAGES, SmartSales, money } from "./smart_sales";

// Zaki in the corner and in three columns: his greeting, the card he reads, the question he
// asks once. Every figure he says is the card's own.

// Zaki's timing. The greeting stays ZAKI_HELLO_MS. A card the pointer rests on ZAKI_REST_MS is
// read after ZAKI_THINK_MS of thinking, and his offer comes ZAKI_FOLLOW_UP_MS later, time enough to
// read him. After ZAKI_CARDS_READ cards, ZAKI_IDLE_MS on nothing brings his one question.
const ZAKI_HELLO_MS = 8000;
const ZAKI_REST_MS = 500;
const ZAKI_THINK_MS = 700;
const ZAKI_FOLLOW_UP_MS = 4500;
const ZAKI_CARDS_READ = 3;
const ZAKI_IDLE_MS = 8000;
// A card of the competitor page (market.js) is read out a word at a time, this fast.
const ZAKI_TYPE_MS = 45;

patch(SmartSales.prototype, {
    // ------------------------------------------------------------------ Zaki

    /**
     * Zaki in the corner: alive -- his eyes follow the pointer, he floats, blinks
     * and waves -- but he analyses nothing on his own. He greets the reader by name; on a card the
     * pointer rests on he thinks a moment, then reads that card's own figures, his face going with
     * them, and offers to open what it adds up from; and once several cards have been read and the
     * pointer rests on nothing, he asks, shyly and once, to work in the branches. Every figure he
     * says is the card's own, so he can never say one the page does not.
     */
    zakiSetup() {
        this.zakiRead = { cards: new Set(), asked: false, resting: null };
        this.zakiLines = [
            _t("Rest on any figure and I will read it for you."),
            _t("I love figures… but I love the branches more."),
        ];
        this.zakiLine = 0;
        const onMove = (ev) => {
            if (this.zakiFrame) {
                return;
            }
            this.zakiFrame = requestAnimationFrame(() => {
                this.zakiFrame = null;
                this.zakiFollow(ev.clientX, ev.clientY);
            });
        };
        onMounted(() => {
            document.addEventListener("mousemove", onMove);
            this.clockTimer = setInterval(() => (this.state.now = Date.now()), 60000);
            document.addEventListener("keydown", this.onMeetingKey);
            this.zakiHelloTimer = setTimeout(() => {
                // He greets into silence only. Already saying something -- a card's steps asked for
                // with «ليه», a card he is reading -- he keeps it: the greeting took the bubble
                // whatever it held, and a «ليه» clicked in the screen's first moment lost its steps.
                if (this.state.zaki.show) {
                    return;
                }
                this.zakiSay(_t("Zaki"), _t("Hello %(name)s! I am Zaki", { name: this.zakiName() }),
                             ZAKI_HELLO_MS);
                this.zakiWave();
            }, 800);
        });
        onWillUnmount(() => {
            document.removeEventListener("mousemove", onMove);
            clearInterval(this.clockTimer);
            document.removeEventListener("keydown", this.onMeetingKey);
            for (const timer of ["zakiTimer", "zakiRestTimer", "zakiThinkTimer", "zakiFollowUpTimer",
                                 "zakiAskTimer", "zakiHelloTimer", "zakiWaveTimer", "zakiIdleTimer"]) {
                clearTimeout(this[timer]);
            }
            cancelAnimationFrame(this.zakiFrame);
            clearInterval(this.zakiTypeTimer);
        });
    },

    /** What he calls the reader, set per user (res.users.retail_zaki_name). */
    zakiName() {
        return this.state.readerName;
    },

    /** His eyes follow the pointer, and he waves when it comes near him. He never jumps. */
    zakiFollow(x, y) {
        const el = this.zakiRef.el;
        const bot = el && el.querySelector(".gss_zaki_bot");
        if (!bot) {
            return;
        }
        const box = bot.getBoundingClientRect();
        const dx = x - (box.left + box.width / 2);
        const dy = y - (box.top + box.height * 0.45);
        const eyes = bot.querySelector(".gss_zaki_eyes");
        eyes.setAttribute("transform", `translate(${Math.max(-2.2, Math.min(2.2, dx / 60))} ${Math.max(-1.6, Math.min(1.6, dy / 60))})`);
        bot.style.setProperty("--gss-zaki-tilt", `${Math.max(-8, Math.min(8, dx / 40))}deg`);
        el.classList.toggle("gss_zaki_near", Math.hypot(dx, dy) < 220);
    },

    zakiWave() {
        this.state.zaki.wave = true;
        clearTimeout(this.zakiWaveTimer);
        this.zakiWaveTimer = setTimeout(() => (this.state.zaki.wave = false), 2200);
    },

    zakiSay(title, text, ms = 6000, extra = {}) {
        clearInterval(this.zakiTypeTimer);
        Object.assign(this.state.zaki, {
            show: true, title, text: extra.ai ? "" : text, shy: false, thinking: false, mood: extra.mood || null,
            actions: extra.actions || [], steps: extra.steps || null, question: extra.question || "",
            ai: Boolean(extra.ai),
        });
        clearTimeout(this.zakiTimer);
        clearTimeout(this.zakiAskTimer);
        if (ms) {
            this.zakiTimer = setTimeout(() => this.zakiHide(), ms);
        }
        if (extra.ai) {
            // Typed out a word at a time, as he works it out.
            const words = (text || "").split(" ");
            let shown = 0;
            this.zakiTypeTimer = setInterval(() => {
                shown += 1;
                this.state.zaki.text = words.slice(0, shown).join(" ");
                if (shown >= words.length) {
                    clearInterval(this.zakiTypeTimer);
                }
            }, ZAKI_TYPE_MS);
        }
    },

    zakiHide() {
        clearInterval(this.zakiTypeTimer);
        Object.assign(this.state.zaki, { show: false, thinking: false, mood: null, scan: null, ai: false });
    },

    get zakiPinned() {
        return this.state.zaki.show && Boolean(this.state.zaki.steps);
    },

    /** A click on Zaki: a turn, and one of his lines. Never a figure. */
    zakiChat() {
        this.zakiLine = (this.zakiLine + 1) % this.zakiLines.length;
        this.state.zaki.spin = true;
        setTimeout(() => (this.state.zaki.spin = false), 800);
        this.zakiSay(_t("Zaki"), this.zakiLines[this.zakiLine], 4500);
    },

    /**
     * What the page's days are compared with, as the server names them (core/model.py _compared, owner
     * «لازم نوضح»):, not «the days compared».
     */
    get vsCompared() {
        return (this.state.data && this.state.data.vs_compared) || _t("against the days compared");
    },

    /** How the card's figure reads against the days compared, and the face that goes with it. */
    zakiReading(kpi) {
        // A card of the competitor page brings his reading of it, worked out from its own figures.
        if (kpi.ai) {
            return { text: kpi.hint || "", mood: kpi.tone === "bad" || kpi.tone === "warn" ? "worried"
                : kpi.tone === "good" ? "happy" : null };
        }
        const lines = [kpi.hint || _t("A click opens what this card adds up from, down to the invoice.")];
        const hasDelta = kpi.delta !== null && kpi.delta !== undefined;
        if (hasDelta) {
            const delta = this.format(kpi.delta, "delta");
            lines.push(this.deltaClass(kpi) === "gss_up"
                ? _t("%(delta)s %(vs)s: better.", { delta, vs: this.vsCompared })
                : _t("%(delta)s %(vs)s: worth a look.", { delta, vs: this.vsCompared }));
        }
        let mood = null;
        if (kpi.tone === "bad" || kpi.tone === "warn") {
            mood = "worried";
        } else if (kpi.tone === "good") {
            mood = "happy";
        } else if (hasDelta) {
            mood = this.deltaClass(kpi) === "gss_up" ? "happy" : "worried";
        }
        return { text: lines.join("\n"), mood };
    },

    /**
     * The pointer resting on a card: he thinks -- the card is scanned, his antenna glows -- then reads
     * it; still resting a little later, he offers to open what it adds up from.
     */
    zakiRest(kpi) {
        const read = this.zakiRead;
        read.resting = kpi;
        clearTimeout(this.zakiRestTimer);
        clearTimeout(this.zakiIdleTimer);
        this.zakiRestTimer = setTimeout(() => {
            if (read.resting !== kpi || this.zakiPinned) {
                return;
            }
            Object.assign(this.state.zaki, { show: true, thinking: true, scan: kpi.key, mood: null,
                                             title: _t("Zaki is reading…"), text: "", actions: [], question: "" });
            clearTimeout(this.zakiTimer);
            clearTimeout(this.zakiThinkTimer);
            this.zakiThinkTimer = setTimeout(() => {
                if (read.resting !== kpi) {
                    return;
                }
                read.cards.add(kpi.key);
                const { text, mood } = this.zakiReading(kpi);
                this.zakiSay(kpi.ai ? _t("Zaki's reading · %(card)s", { card: kpi.label })
                    : _t("Zaki · %(card)s", { card: kpi.label }), text, 0, { mood, ai: Boolean(kpi.ai) });
                this.state.zaki.scan = null;
                clearTimeout(this.zakiFollowUpTimer);
                if (kpi.drill || kpi.page) {
                    this.zakiFollowUpTimer = setTimeout(() => {
                        if (read.resting === kpi && this.state.zaki.show && !this.zakiPinned) {
                            this.state.zaki.question = _t("Shall I show you what it adds up from?");
                            this.state.zaki.actions = [{ label: _t("Yes, show me"), kpi }, { label: _t("Later") }];
                        }
                    }, ZAKI_FOLLOW_UP_MS);
                }
            }, ZAKI_THINK_MS);
        }, ZAKI_REST_MS);
    },

    zakiLeave(kpi) {
        const read = this.zakiRead;
        if (read.resting === kpi) {
            read.resting = null;
        }
        clearTimeout(this.zakiRestTimer);
        clearTimeout(this.zakiThinkTimer);
        clearTimeout(this.zakiFollowUpTimer);
        this.state.zaki.scan = null;
        if (this.zakiPinned) {
            return;
        }
        clearTimeout(this.zakiTimer);
        // His question waits a moment, so a pointer moving on to its button does not lose it.
        this.zakiTimer = setTimeout(() => this.zakiHide(), this.state.zaki.actions.length ? 4000 : 1500);
        clearTimeout(this.zakiIdleTimer);
        if (!read.asked && read.cards.size >= ZAKI_CARDS_READ) {
            this.zakiIdleTimer = setTimeout(() => {
                if (!read.resting && !this.zakiPinned && !this.state.drill.length) {
                    read.asked = true;
                    this.zakiAsk();
                }
            }, ZAKI_IDLE_MS);
        }
    },

    /** Once several cards have been read and the pointer rests on nothing: shyly, once. */
    zakiAsk() {
        this.zakiSay(_t("Zaki"), _t(
            "What do you think of my work, %(name)s? Could you take me down to work with you in the branches?",
            { name: this.zakiName() }), 9000);
        this.state.zaki.shy = true;
        this.zakiWave();
    },

    /** A button under his question: the card's rows, or nothing. */
    zakiAnswer(action) {
        this.zakiHide();
        if (action.kpi) {
            this.openKpi(action.kpi);
        }
    },

    zakiClose() {
        Object.assign(this.state.zaki, { show: false, actions: [], steps: null, question: "" });
    },

    get trust() {
        const f = this.state.data && this.state.data.freshness;
        return (f && f.trust) || null;
    },

    /** The period buttons say whether today's and yesterday's figures are whole yet. */
    periodChip(choice) {
        const trust = this.trust;
        if (!trust || !["today", "yesterday"].includes(choice.id)) {
            return null;
        }
        const whole = trust[choice.id];
        return { text: whole ? _t("complete ✓") : _t("still partial"), whole };
    },

    /** «ليه الرقم ده كده»: a money card taken apart, each step opening its rows, adding up to it. */
    zakiWhy(kpi) {
        clearTimeout(this.zakiRestTimer);
        clearTimeout(this.zakiThinkTimer);
        clearTimeout(this.zakiFollowUpTimer);
        this.zakiSay(_t("Why %(card)s is this figure", { card: kpi.label }), "", 0, { steps: kpi.steps });
    },

    zakiStep(step) {
        if (step.drill) {
            this.zakiClose();
            this.openDrill(step.drill);
        }
    },

    // ------------------------------------------------------------------ Zaki in three columns

    laneNotes(section, lane) {
        return section.items.filter((note) => lane.tones.includes(note.tone || "info"));
    },

    toggleWhy(note) {
        this.state.why[note.text] = !this.state.why[note.text];
    },

    // «ليه بقولك كده»: which page's figures the rule read, and what the note is worth.
    why(note) {
        const page = PAGES.find((p) => p.id === note.source);
        const parts = [_t("A fixed rule over the figures of «%(page)s».", { page: page ? page.title : note.source })];
        if (note.impact) {
            parts.push(_t("It is worth about %(value)s EGP.", { value: money(note.impact) }));
        }
        if (note.drill || note.page) {
            parts.push(_t("Click it for the rows behind it."));
        }
        return parts.join(" ");
    },
});
