## A declined tool ends the plan with the answer (2026-12-15)

**Chat** · When you decline a tool a planned task asked for, the answer written without it stays, with one note after it saying the task stopped there.

Before, the task check sent the model back after its answer until the task stopped as "no_progress", "0/3". The model wrote its answer up to three times, and the page showed those copies as plain text with their Markdown asterisks, followed by the stop summary. The plan card still showed step 1 as Running under a turn marked Completed.

<details>
<summary>What changed</summary>

- A call you decline on its approval card blocks the step it was asked for, with the decline as the reason. When the model then writes its answer, the task ends there with the reason `declined:<tool>`. The model is not sent back to ask for the tool again.
- The answer stays the turn's answer. The stop note follows it once, in the language of your message: "Task stopped before completion: you declined the tool python_exec, so it did not run, and anything above was written without it." Other stop reasons still replace the model's claim with the summary.
- The stop summary, its step lines, the unpriced-call note and the read-only question now come from the catalog in English and Arabic. Each step's status uses the plan card's word, and a line is shown only when it lists steps.
- A step left open when its task ended reads "Not done" (لم تُنجز) on the card, in chat apps and in the summary. A finished turn's card never shows a running step.
- Narration, the model's text kept above the answer, renders as Markdown, as the answer does.

</details>
