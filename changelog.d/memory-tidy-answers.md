## Memory tidy-up: the model answers, and a project note is no secret (2026-12-15)

**Memory** · A memory review now gets the model's proposals, says when a part came back empty, and no longer proposes to forget a note that only mentions an app id.

<details>
<summary>Details</summary>

- Each review call asks the model not to reason first. DeepSeek's model reasoned by default and spent the whole answer budget on it, so a review paid for its calls and read nothing back.
- A part that comes back with no answer is the review's stated reason on the page, in English and Arabic.
- A fact counts as a secret only when its value stands close to a credential word; an app id or a bot id is public and no longer counts.
- Stop works even when pressed before the section has read the running review.

</details>
