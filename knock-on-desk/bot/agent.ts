import { defineAgent } from "@grok/agent-sdk";

export default defineAgent({
  name: "Knock-on Desk",
  model: {
    id: "grok-4.7",
    params: [
      { id: "reasoning_effort", value: "high" },
      { id: "fast", value: "true" },
    ],
  },
});
