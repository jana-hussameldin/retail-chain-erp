/** @odoo-module **/
// The same bar over a kanban: the month card and the status figures read the action's context
// exactly as over a list, so a screen can open on its cards and switch to its rows without the bar
// changing under the reader.
import { registry } from "@web/core/registry";
import { kanbanView } from "@web/views/kanban/kanban_view";
import { KanbanController } from "@web/views/kanban/kanban_controller";
import { RetailQuickBar } from "./quick_list";

export class RetailQuickKanbanController extends KanbanController {
    static template = "ar_theme.QuickKanbanView";
    static components = { ...KanbanController.components, RetailQuickBar };
}

registry.category("views").add("retail_quick_kanban", {
    ...kanbanView,
    Controller: RetailQuickKanbanController,
});
