## The IDE's checkpoint review keeps lines that begin with -- or ++ (2026-12-18)

**Web UI** · In the IDE, splitting a change into parts no longer drops a removed line that begins with `--` (a YAML `---` line, an SQL comment) or an added line that begins with `++`, so restoring one part puts back the right text.

Thanks to Ali Zulfiqar ([codewithfourtix](https://github.com/codewithfourtix)) for the fix and its tests (#281).
