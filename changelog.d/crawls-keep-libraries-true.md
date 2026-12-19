## Crawls keep what they hold true, and keep their place (2026-12-17)

**Research** · A refresh no longer leaves old text searchable, a stopped crawl keeps its place for Resume, and an error page is never saved as a page.

<details>
<summary>What changed</summary>

- A page that now redirects to another, or now says what another page says, loses its old text when the library is refreshed. The page that now holds the text is never the one taken out, also when a stopped crawl is resumed.
- Each refresh checks the stored pages it checked least recently, so a removed page is found even in a large library or with a small page limit: at a limit of one page, one refresh in four checks a stored page. Those checks count toward the page limit you set.
- If a removed page cannot be taken out of the library, the crawl reports it as a failed page instead of hiding it among skipped pages. Kazma tries again in the same crawl, and a later Refresh tries again in its turn without holding up the other pages.
- A crawl whose library is deleted and made again under the same name while it runs stops. It never writes into the new library or takes the new library's pages out.
- A stopped crawl is never pushed out of the crawl list by newer ones. It waits 30 days for Resume. Resume picks up the retries and the run of refusals where they stopped.
- A Stop that arrives before a crawl has started still ends it, and the library is free for the next crawl.
- An error answer, such as an API's "not found", is never saved as a page or kept in the read cache. A saved redirect is checked against the destination's current robots.txt before it is reused.
- Remote request limits can be set per provider and per space, and a refusal names the limit that ran out. When very many providers and spaces have used requests today, a new one is refused instead of another's count being forgotten.
- A web PDF's temporary copy is always removed, even when the disk is full or the read is cancelled at any point.

</details>
