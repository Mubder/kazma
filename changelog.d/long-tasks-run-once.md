## Long tasks never repeat an action outside, and keep your decisions (2026-12-17)

**Chat** · After a restart, a "continue" or a scheduled retry, Kazma does not send, post or create the same thing a second time.

A send, a post, a push, an MCP or plugin write, or a command run for a step that acts outside now runs once for the work it belongs to. When the same request comes again, Kazma says it already ran and when, and does not run it again. When Kazma cannot know whether it happened, it asks you, and runs it again only after you answer "retry" or ask for it again in your own words. Files and test runs are still done again, so their result is the one on disk now. A scheduled job's retry no longer sends what the first attempt sent, and its next date sends as usual.

A plan step now closes on the call that did it, including MCP and plugin writes and steps that name a file, a page or a handle. A call that only read something, or went to another address, page or file than the step names, no longer closes it. A step you skipped, declined or kept out is settled, also in plans saved before: "continue" goes on with what is left. When Kazma starts, it no longer asks about a send that is still running.
