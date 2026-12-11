// CON-550 hello-world gate for OpenCode 1.19.5. Not the gate.
// A throw from tool.execute.before blocks the call and the message reaches the model.
// OpenCode puts no timeout on this hook, so the real adapter needs its own deadline.
// There is no "ask" here: in `opencode run` a permission request is rejected automatically.
export const GuardrailsHello = async () => ({
  "tool.execute.before": async (input: { tool: string }, output: { args: { command?: string } }) => {
    if (input.tool !== "bash") return;
    const command = output.args.command ?? "";
    if (command.includes("hello-deny") || command.includes("hello-ask")) {
      throw new Error("hello-world gate: the command contains hello-deny or hello-ask");
    }
  },
});
