## The Knowledge Library says what it could not do (2026-12-17)

**Research** · Deleting a library removes every copy or says which one is left, and a search that could not run says so instead of "no hits".

Deleting a library now removes its meaning vectors and fetched pages, or the answer names the copy Kazma could not remove yet, and every repair pass tries again until it is gone. A page added while its library was being deleted no longer writes its text back, and never lands in a library made again under the same name. Taking a document out of a library now removes its text too, not only its place in search.

When the keyword index cannot be read, a search answers from meaning search and says the results may be incomplete; when nothing can answer, the page (in English and Arabic), the agent and the chat command say the search could not run. Both hold for English and Arabic searches. A document added from Documents now respects the space's Knowledge limit, as pages and crawls do. A newly saved embedding model reaches every library at once, so one search never compares two models' vectors. The repair pass alerts when the embedder makes no vectors, keeps time to embed new libraries, and no longer claims every chunk has a vector before it has measured every library.
