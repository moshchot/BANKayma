import {ListController} from "@web/views/list/list_controller";
import {listView} from "@web/views/list/list_view";
import {registry} from "@web/core/registry";

export class AccountMoveLineInternalListController extends ListController {
    async openRecord(record) {
        return this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "account.move",
                views: [[false, "form"]],
                res_id: record.data.move_id[0],
                context: record.context,
            },
            {
                onClose: async () => {
                    await record.model.root.load();
                },
            }
        );
    }
    async createRecord() {
        return this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "account.move",
                views: [[false, "form"]],
                context: this.props.context,
            },
            {
                onClose: async () => {
                    await this.model.root.load();
                },
            }
        );
    }
}

export const AccountMoveLineInternalList = {
    ...listView,
    Controller: AccountMoveLineInternalListController,
};

registry
    .category("views")
    .add("account_move_line_internal_list", AccountMoveLineInternalList);
