import { defineEval, includes } from "@grok/agent-sdk/evals";

export default defineEval({
  tags: ["smoke"],
  description: "Desk cites the earnings validity window from the tool.",
  async test(t) {
    await t.send("财报事件默认要复核多久、硬性截止是多少天？请用 validity_windows。");
    t.succeeded();
    t.calledTool("validity_windows", { input: { event_type: "earnings" } });
    t.check(t.reply, includes(/21|三周/));
  },
});
