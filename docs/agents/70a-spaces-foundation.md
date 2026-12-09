<!-- AGENTS.md, piece 70a-spaces-foundation. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 70. Spaces: the foundation (`kazma_core/spaces/`, 2026-11-17)

Several people on one Kazma (`docs/plans/SPACES_PLAN.md`; its "State of the
items" table says what is done). A space's id is the stores' `tenant_id`.
Stage 1's foundation is in; Spaces is NOT enforced, and the one switch
that turns it on (S1-33, below) is refused until its preconditions hold, so
an install with one account behaves as before.

- **The scope is space and asker, bound together** (`spaces/scope.py`):
  `bind_scope(space_id, asker)` binds both and the tenant ContextVar;
  `install_work(reason)` declares work of the install, which reads no
  space. `require_scope` / `require_space_id` answer the bound scope; with
  nothing bound they answer the owner's scope only while the install does
  not enforce Spaces, and raise `NoSpaceBound` once it does.
  `tenant_isolation.require_tenant_id` asks them. Never catch `NoSpaceBound`
  to fall back to `default`, and never write a new `or "default"` for a
  tenant: the ratchet in `tests/test_no_space_no_data.py` counts the ones
  left and only goes down (the four left are in `memory/recall.py`, which
  the memory session holds, since 2026-11-22). A stored record that names
  no space is read with `scope.space_of_record` (written before Spaces: the
  owner's, N19). A parameter some caller leaves out resolves with
  `scope.space_named_or_bound`: the owner's while Spaces is off -- what
  such code wrote before, so nothing moves -- and the bound space once it
  is on. Not `require_space_id` there: while Spaces is off it answers the
  ambient tenant and refuses inside `install_work`, which would move rows
  today. Work of the install or the machine that needs the owner's space
  names `OWNER_SPACE_ID` and says why. Enforcement is one stored switch
  (`identity.ENFORCED_KEY`) kept in memory (`scope.spaces_enforced`): asking
  for a space reads no settings.
- **Work that knows one row's space says it** (`spaces/row_work.py`, S4-01
  step 0a). Code no request binds -- a job's stages, a recovery, an ending, a
  spool drain -- ran unbound, or in the space of whoever started it. Real work
  for a row runs in `work_of(space, asker)` (`work_of_async` in a coroutine:
  the whole scope, the asker while a member, else `acting_account`; a row of
  no space, or of one being erased, is refused); a person's own act in another
  space of theirs (a move) runs in `resolve_act_of`, as them or refused
  (`AskerLeft`), asked after any wait, never the fallback; only
  statements that name the row's space run in `statements_of(space)`, which
  changes no one's scope; a row Kazma keeps for itself (a memory's mirror
  copy, its vector) is written in `row_statements(space)`: the row's own space
  where Kazma does the work (nothing bound, or the install's door said), the
  bound (or declared) space where a request or a turn does -- a store never
  moves a request into another space (S4-01 0b); a row of another space
  there keeps that door, said as `cross`, which step 1's report counts as a
  finding and `door_hides` tells a delete not to trust (0b review M1, L3);
  the install's own (about every space, or none) run
  in `install_statements(reason)`, declared in `INSTALL` of
  `tests/test_row_work_gates.py`, both ways, and only where no request comes
  with an id of its own; every use of the others is declared there too, with
  where its space comes from and as it is written (`ROWS`), every caller of
  `acting_account` (`ACTS_FOR_A_SPACE`) and every file that binds a scope
  itself (`BINDERS`; none from a request's own words); a loop for every space starts in `install_loops`. A
  loop over rows of several spaces enters one per row. Never held across a
  `yield`. With Spaces off they bind nothing. Report mode (below) asks
  `Door.now` at every checkout; nothing decides by it yet, and
  `tests/_space_door.py` asks at a store's own methods.
- **Every checkout of Kazma's own Postgres is counted by its door** (S4-01
  step 1, report mode, `db/space_doors.py`, 2026-11-26). The shared pool's
  `connection` (and so `execute`), the checkpointer's pool
  (`checkpoints_pg.ReportedCheckpointPool`) and the memory mirror's and
  pgvector's connections, when their address is Kazma's own database, call
  `space_doors.checkout(pool)` first: it asks `Door.now` and counts the
  checkout by door (`space`: `scope` or `row`; `install`: `statements` or
  `work`, with the reason; `none`: a tenant only, or nothing), pool and
  caller (the nearest function of Kazma's own, six for `none`; no space id,
  no row). Nothing is sent and nothing refused, Spaces on or off; a failure
  in the counter is counted and said once. One INFO per caller with no door
  that the report does not hold yet. The report is `space_doors.json` in the
  data folder, added to by the maintenance runner (`space door report`) and
  at a stop; `scripts/space_doors_report.py` prints it against the lists
  below (the file never forgets: `--since` the deploy that fixed a caller).
  The settings table is the install's (`ConfigStore._pg_access`,
  decision 4). **A new connection or pool is a door that counts, or one of
  the install's own sign-ins, declared with why** (`MADE`; read through the
  file's own imports, every spelling psycopg allows); a helper that
  only passes a statement on goes in `space_doors.DOOR_FUNCTIONS`, so the
  report names who wanted it; every function that checks a connection out is
  in `CHECKOUTS`; a caller known to go through no door is in `KNOWN_OPEN`,
  with the step that gives it one and the functions that check out on its
  way (a new one inside it is new), and leaves when that step lands
  (`tests/_space_door_lists.py`; gate `tests/test_space_doors_gates.py`, both
  ways, planted connections, checkouts and a door that stops counting as
  controls; behaviour `tests/test_space_doors.py`, real pools
  `tests/test_space_doors_postgres.py`). `KAZMA_SPACE_DOOR_REPORT=0` turns
  the counter off.
- **Every Kazma table on Postgres has a second-lock rule** (S4-01 step 2,
  `db/row_security.py`, 2026-11-26; nothing arms it yet). `RULES` gives each
  table of `pg_backup.KAZMA_PG_TABLES` -- and pgvector's under its configured
  name (M9) -- one rule: a space's (policy `kazma_space_rows`, `TO PUBLIC`,
  enabled never forced, a row's space `COALESCE(NULLIF(x, ''), 'default')`
  for every table, M6), the intake mutex's narrow grant, or the install's (no
  grant, no policy). The rights of the role `kazma_space` are per table
  (M12: audit and job events SELECT, INSERT; reservations SELECT; blobs no
  DELETE). The policy compares with `kazma_space_id()`
  (`KAZMA_PG_FUNCTIONS`: raises 42501 when no space or `''` is set; every
  restore makes it). **A new Postgres table needs its rule**, in `RULES` and
  in the rights block of `deploy/postgres/kazma_app_role.sql`, which is
  generated from it (`row_security._role_sql_rights()`); the role, its
  membership (`kazma_app` holds it with INHERIT FALSE, SET TRUE; it is a
  member of nothing) and those rights live in that file (M11), granted on a
  space's table only where its policy is on. `apply(url)` puts what is
  missing in place as the tables' owner only (a login that owns nothing would
  blind the install), one table per transaction, 300 ms lock wait, a few
  tries, one budget (M15), and adds the checkpoints' `space_id` column only
  with no space set (its default is the transaction's space). `check(url)`
  compares the catalog with the rules both ways (role, membership, function,
  row security, policies, rights incl. PUBLIC's, schema CREATE, default
  privileges, views, SECURITY DEFINER functions); `space_rows` lists rows
  whose space the registry does not know (M6) and `prove` adds a connection
  as the role (`space_conninfo`: the address's own options kept, the role
  last, M10). A table made later gets its rule as it is made
  (`ensure_schema` -> `apply_made_tables`; the checkpointer after `setup()`),
  only once `apply` succeeded in this process (`in_place`) and only in a
  database that holds the rules: with Spaces off nothing more is sent, and
  where the rules are not, one read safe on the store's own path
  (`_HOLDS_RULES_SQL`, every name and operator written whole) and the
  store's session untouched; each table's rule is put in place on the
  pinned catalog path (`_apply_table`).
  `kazma doctor` and `kazma spaces migrate --check` show it (not a
  precondition, decision 3); `scripts/row_security.py` checks, lists, proves
  and applies by hand. Gates: `tests/test_row_security_rules.py` (rules both
  ways, every schema maker's `CREATE TABLE`, the role file's rights, the
  function, the address, nothing more sent; controls planted), real Postgres
  `tests/test_pg_row_security.py` (the role file and its repairs, apply
  once, each planted difference, a space's own rows only, no space raises,
  M6, the refusals, a dump's lock left, tables made later, dump, restore,
  the upgrade's copy, the rehearsal, the remove file). Step 2 review: how
  Kazma's login holds the role has one answer, `_membership`, read from
  `pg_auth_members` (`pg_has_role` says yes for a superuser and for a
  PostgreSQL 16 creator's own grant, which has no SET); `apply` grants it
  explicitly and is not `complete` while a role, function or schema finding
  remains (`Applied.unresolved`); a grant or function it may not touch is
  said, never raised. The policies call `public.kazma_space_id()`, which
  PUBLIC may not run (a reader set up to run no function stays one), nor
  any function of `KAZMA_PG_FUNCTIONS`: each DDL revokes it, `apply` does,
  and every whole restore (the upgrade's and the move's copies, the compose
  upgrade, the migration bundle's import) calls
  `pg_backup.revoke_public_execute` after, which fails when PUBLIC still may
  (delta review N1, N4). `rows`
  and `prove` read a database the rules never reached (a missing rule column
  is the owner's rows) and count every space's table in full: on live, when
  it is idle. `scripts/row_security.py` takes another address only from an
  environment variable it is named (`--url-from`), never its command line
  (§26 D); `kazma doctor` gives the catalog one line while nothing is
  armed, and one more, in English and Arabic, on whether the running Kazma
  armed it: read from the server's record by `second_lock.running_kazma`
  (the same reading as the precondition's, `_kept_reading`; the file only,
  never the database or the reference; stale or missing is "not known").
- **Once armed, the shared pool has a space half** (S4-01 step 3,
  `db/postgres_pool.py`, `db/row_security.py`; nothing arms it yet but tests:
  `row_security.armed()`, step 6 arms at start). `PostgresPool.connection`
  asks `row_security.checkout_space()`: nothing said is `NoSpaceBound` before
  anything is sent; the install's door is the owner's pool as today; a
  space's goes to a second pool on the same address that signs in as
  `kazma_space` (`space_conninfo`; every new connection checked to be that
  role, M10), as large as the install's (M2), and opens the transaction with
  `BEGIN; SELECT set_config('kazma.space', ...)` in one message, its result
  read (M3). After that transaction ends the checkout refuses a second one
  (M4); an install checkout inside a space one is refused unless declared
  (`install_inside_a_space`, M13); a space half that cannot sign in while
  the owner can is its own problem, said, not §44's outage (M1). Those
  refusals are `NoSpaceBound`s: no other store answers for them (H2). The
  step 3 review: the checkout's one message also reads `current_user`, and
  a connection that is not `kazma_space` is closed and refused
  (`_NotTheSpaceRole`); the pool's reset (`end_space`) sends `CLOSE ALL;
  UNLISTEN *; SELECT pg_advisory_unlock_all(); RESET ALL; RESET ROLE;
  DISCARD TEMP` -- a session `SET ROLE NONE` a checkout left made the next
  checkout, in another space, the owner (`RESET ALL` leaves the role), and a
  cursor held past its commit read the first space's rows into the next
  (M1, delta N1); not `DISCARD ALL`, which drops psycopg's prepared
  statements. Settings statements are declared inside a space checkout (the
  space role holds none of the settings table's locks), and only
  `ConfigStore._pg_access` may declare one (a gate, delta N2); the mirror
  reads its region and conflict policy before its checkout (M2, N2). Armed, a refusal is one whether or not
  Spaces is enforced (`pg_helpers._space_refusal`, M3). A cursor of the
  ended transaction is refused too (L1); a held connection rolls back what
  its store left open (L2); a failed space checkout is judged once a minute
  and said as a refused sign-in, connections of another role or a full
  pool (L3); a row of no space's shape is refused before a connection
  (`_NotASpace`, L4); a space checkout inside another is refused unless
  declared (`space_inside_a_space`, L5); while not armed, a workload's
  statements reach the server and nothing more, recorded on the wire by a
  proxy (L7, delta N3). After a deploy,
  read `scripts/space_doors_report.py --since <the deploy's time>`: older
  entries say `none` and are listed as new (L6). Not
  armed, the pool takes today's path and opens no space half. The workers'
  metrics table, which has no space, is the install's
  (`TaskStore.record_worker_metric` and its two readers); so is the chat
  store's whole read into its one cache (`_load_all_from_primary`):
  `KNOWN_OPEN` is empty. The memory mirror and pgvector on Kazma's own
  database take the shared door once armed (`PostgresPool.held_connection`,
  a checkout held until `close()`, tuple rows); elsewhere they stay outside
  the lock. Gates: `tests/test_pg_space_pool.py` (the doors, real Postgres,
  each with its control) and `tests/test_pg_armed_flows.py` (documents,
  swarm, chats and the mirror armed and enforced, seeded as requests bind:
  each space reads its own; not armed as the control).
  `KAZMA_TEST_SECOND_LOCK=armed` runs any Postgres suite armed
  (`tests/_second_lock_armed.py`: the rules put back and the lock armed
  again at each module, with no backfill); a test there that reaches the
  database with nothing bound fails.
- **The checkpointer's door** (S4-01 step 4, `checkpoints_pg.py`,
  `db/row_security.py`, the gateway's `stores/checkpoint.py`; nothing arms
  it). The checkpointer's pool asks `row_security.checkpoint_door()` at each
  checkout. Spaces off and not armed: today's path, nothing more sent.
  Spaces enforced: a space's checkout opens its transaction in the space
  (`BEGIN` and `set_config` in one message, `await conn.execute(...,
  prepare=False)`: never `pgconn.exec_` on the loop, review H4, a gate) and
  ends it with `COMMIT` or `ROLLBACK`, so the rows it writes are stamped
  with the space, armed or not (M7); the install's door and nothing said take
  today's path until armed. Armed, a space's checkout goes to the space half
  (an async pool signed in as `kazma_space`, opened on the loop at its first
  use, every connection role-checked and given back reset, as the shared
  pool's), nothing said is refused. `CheckpointManager` runs each saver call
  in the thread's own space (`_door`: its record, or the bound space for a
  call that names no thread); its listing takes each step in the door and
  hands the row on outside it (M5: a door held across a `yield` stays in the
  consumer). `aprune` keeping the latest is refused in a space's checkout
  (L1). A whole `apply` ends with the backfill (design 7.3, at every whole
  pass, not at each checkpointer open): every checkpoint row gets its
  thread's space from `thread_scopes.db`, NULL for the owner's, a wrong
  stamp back -- set-based, the records loaded once into a temporary table,
  two statements per table under the schema lock with a statement timeout
  (step 4 review L6). It trusts this install's records only on this
  install's own database -- its own address, or any other way to the same
  server and database, told by the server's system identifier and the
  database's name. That is `availability.kazma_database`, the one answer to
  "is this Kazma's own database", which the memory mirror and pgvector ask
  too (step 5 review M1: they decided by address, so through another name
  for Kazma's database they signed in as the tables' owner, whom row
  security does not hold, and read every space's rows;
  `tests/test_kazmas_own_database.py` finds any other own-database decision
  -- an identity read in SQL, a comparison with Kazma's own address, a parse
  of it to compare -- each planted as its control, delta review N3). Another
  address is told by identity only while the lock is armed, and in the
  operator's `apply` (`by_identity=True`); not armed, by address alone with
  no I/O, as before (step 5 delta review N1: during an outage every mirror
  and pgvector connection paid two failed 5 s identity reads first). The
  read uses the asker's own timeout, and one that fails is not read again
  for `UNTOLD_FOR_SECONDS` (30 s). Two system identifiers tell; a start time
  (a login that may not read `pg_control_system()`) tells nothing, nor does
  a restart between two reads: "not told" (delta review N2). The mirror and
  pgvector keep an answer only once it cannot change (told armed, or Kazma's
  own by address). An answer not told is never "another database": armed,
  the mirror and pgvector refuse the address as a space refusal and ask
  again later, never reaching it on their own sign-in as the owner; the
  backfill says it could not tell, at WARNING, with the remedy (run again).
  It is asked on its own connection, so the
  apply's stays outside a transaction and the schema lock is not held across
  the backfill (step 5 review L1). A physical copy -- a `pg_basebackup`
  clone, a promoted standby -- shares the identifier and the name and counts
  as Kazma's own: Spaces on replicas is not covered. The script reads this
  install's files even with `--url-from`. Elsewhere `Applied.not_backfilled`,
  and the script exits 1 with one message naming the remedy (review M2,
  delta review N3, second delta review L2). It reads the records read-only,
  and a missing record store, an empty one while rows carry a space, or one
  that cannot be read keeps `apply` from being complete, changing nothing
  (M1: a missing store used to be made empty and read as "no threads").
  The checkpointer's space checkout does not mark `holding(space)` as the
  shared pool's does: a context variable held across LangGraph's yields
  would leak into the consumer (M5), so step 3's nested refusals do not
  cover it (L2). Its pools' connection check gives back the cancel
  psycopg_pool swallows (`checkpoints_pg._check_kept_cancel`: 3.3.1 counts
  `CancelledError` among a client's errors and goes on; the check takes the
  cancel off the task's count and asks for it again, so it lands at the
  pool's next wait and a timeout or `wait_for` ending there is still a
  `TimeoutError` -- never a second cancel, delta review N1; for upstream,
  L1); a closed or closing pool makes no space half: `close()` says it is
  closing before it awaits the old half, as `closed` turns True only after,
  and the half asks again under its lock (L3, delta review N2, second delta
  review L1) and once more after it opened: a pool closed while its half
  opened (a psycopg_pool release whose `open` yields) closes that half and
  raises `PoolClosed` (step 5 review L2). Gates:
  `tests/test_pg_checkpoint_spaces.py` (real Postgres, the saver called
  directly: wire, stamp, a space's own threads, refused, backfill, the
  backfill's trust, prune; each with its control) and
  `tests/test_checkpoint_doors.py` (the door's answers, the manager, M5 and
  its control, the H4 gate over `exec_` and the sync senders, a Stop and
  a window ending in the check, a half asked for of a pool closed, closing,
  or closed while it waited for the lock). No flow moves a thread between spaces: the chat
  move forks, its copy written under the target's scope.
- **Every Postgres suite armed** (S4-01 step 5; nothing arms the product).
  The chat move runs armed end to end on Postgres (no restamp: thread
  records never change, and the move forks under the target's scope), and
  the faults hold armed: a space role lost while running (refused and said
  as the space half's, never an outage), `/health/ready` and `/health/deep`,
  the audit prune (`tests/test_pg_second_lock_faults.py`). The whole
  Postgres suite runs armed as well as not, and so does CI's Postgres job:
  a second step on a fresh database with `KAZMA_TEST_SECOND_LOCK=armed`
  (step 5 review M2; `tests/test_postgres_suite.py` holds the job to it,
  each rule with its control). Each run checks it is what it says
  (`tests/test_pg_armed_is_armed.py`): from space A a store read and a raw
  SELECT of B's task, and a statement with no space, read across unarmed
  and are refused armed. Each test binds what the
  request or turn it stands for would (`tests/_as_request.py`: `as_owner`,
  the tenant middleware's answer with Spaces off; `in_space`; the real
  tenant middleware in front of a test's own app); a store test's own seeds
  and checks are the install's (`tests_own`, `own(store)`); a private part
  of a declared pass, called directly, takes that pass's door; a thread a
  test starts says its own. A test that pins how an install reads with the
  lock not armed says so (`not_armed`; every arm or disarm in the tests is
  `not_armed` or `lock_armed`, `tests/test_armed_state_declared.py`): Spaces
  off as before (`spaces_off`, which holds armed by step 6: the lock arms
  only with Spaces enforced and switching Spaces off disarms it) -- step 1's
  report mode, the first lock's controls, a database of a test's own that
  never had the rules, the mirror's own connections, and a restore of the
  shared tables while running, which takes the space role's rights until a
  whole `apply` (step 6 puts them back). A disarmed test's armed answer is
  pinned beside it where it matters: armed, a delete of a fact kept under
  another space reads gone and the copy stays (`tests/test_pg_armed_flows.py`),
  the answer step 6's arming proof stands in for. The armed run found two
  faults, each fixed with its class: a closed shared pool made a space half at its next space
  checkout and wrote through it (`PostgresPool._space_half` raises
  `PoolClosed`, as the checkpointer's does; a gate reads every
  `_space_half`, `tests/test_checkpoint_doors.py`), and a catalog read lost
  a column through a store's dict-row cursor (`row_security._rows` refuses a
  short row; a gate: each query names its columns once). The proof that
  nothing is blinded: the space matrix runs on Postgres armed (every route
  and tool in its own space; a Documents case speaks of the documents it
  seeded, the shared tables holding the cases before -- A's set aside, B's
  never: a document of B's in A's listing is a leak whichever case made
  it, step 5 review L3), and every
  maintenance sweep does the same armed as not
  (`tests/test_pg_sweeps_armed.py`: one database seeded in three spaces,
  copied, each copy's sweeps in a process of their own as the cadence runs
  them; the same outcomes, warnings and rows, while the sweeps changed rows
  of every space; the control, a sweep with its install declaration taken
  away, is seen).
- **Arming the second lock** (S4-01 step 6, `db/second_lock.py`):
  - **At start only, only with Spaces enforced.** `arm_at_start` runs once
    in the server's start, right after the Spaces switch is read, and only
    when the owner's switch `KAZMA_PG_ROW_SECURITY=1` asks for it: Postgres,
    Spaces enforced by its stored switch (`scope.enforced_by_switch`, never
    `as_if_enforced`), a whole `apply` (backfill included), `prove`
    holding, and the connection budget fitting; then `row_security.arm()`,
    the product's only way to arm (it refuses with Spaces off; `_arm` is the
    tests' seam, and a gate refuses any other arm in the product). Anything
    missing: not armed, a WARNING, the alert
    `spaces.second_lock_not_armed` and an open problem (decision 3). Never
    later in a running process (review M7). What it decided, and every
    change since, is kept in `<data dir>/second_lock.json`
    (`second_lock.RECORD_FILE`, declared in `store_registry`; never the
    database's address) for the commands run beside the server. The start
    calls it through `eventloop.run_where_no_loop` (2026-12-05):
    `create_app()` runs on uvicorn's loop thread, and inline the proof's
    reference met that loop ("Cannot run the event loop while another loop
    is running", `reference_failed`) -- on live it never armed, while the
    command line's `prove`, with no loop, held. Tests:
    `test_a_start_on_the_servers_loop_arms_the_lock`,
    `test_create_app_on_a_running_loop_arms_where_no_loop_runs`; the class
    gate is §26 E's. Its alerts are still delivered from the server's loop
    (`eventloop.calling_loop`, §26 E), and every statement of the
    reference is bounded (`reference_schema.STATEMENT_TIMEOUT_MS`, the
    address's own `statement_timeout` winning): the start waits for it.
  - **Spaces switched off disarms it** (`identity.prime_enforcement` ->
    `second_lock.spaces_switched_off`): with Spaces off nothing is bound, so
    armed every unbound checkout would be refused for the process's life
    (step 3 review M3). Not refused instead: the switch is a settings write,
    other processes make it too, and this process only follows it. So an
    install with Spaces off is never armed, which is what the tests of
    "Spaces off, as before" rest on (`tests/_as_request.spaces_off`; a gate
    keeps them saying it). Said: the alert `spaces.second_lock_disarmed`
    and an open problem until a start arms it again.
  - **The proof compares memory's copies** (`memory/copy_spaces.py`): for
    the mirror and pgvector in Kazma's own database (told by identity), a
    row kept under another space than its local row's, a local memory of
    no space (`telegram:42`), or a copy whose address cannot be told
    refuses to arm (0b delta review L-b, section 15 I). Every space table
    memory makes is compared (gate).
  - **A restore while armed**: a refused right (`42501`) on a space half,
    or the mirror's "went back" probe, starts one look (a thread, at most
    once a minute): `check`, and a whole `apply` when something is missing;
    not put back, the alert `spaces.second_lock_not_in_place`. Every space
    half's checkout hands its driver errors to `space_right_refused` (gate).
  - **Every 15 minutes while armed** the maintenance sweep "second lock
    rules" (`second_lock.check_rules`) reads the rules again. **A drift is
    not always refused**: row security off, a second permissive policy,
    PUBLIC's rights (TRUNCATE ignores row security) or SUPERUSER/BYPASSRLS
    on the space role OPEN a space's rows to the others until the next look
    (at most 15 minutes), and no refused statement shows them. The look runs
    a whole `apply` (Kazma's own pieces only: its "complete" says nothing of
    anything else), then `row_security.remove_opening` (as the tables'
    owner, each change said at WARNING: a PERMISSIVE policy that is not
    Kazma's on a table of the rules and applies to the space role -- to
    PUBLIC, to it, or to a role it is a member of; PUBLIC's rights there,
    on the whole table or on single columns; the space role's own grants
    beyond the rules, on a relation elsewhere or the use of another schema;
    CREATE on the schema; the role's SUPERUSER or BYPASSRLS. A REVOKE is
    read again, since a non-owner's only warns. A RESTRICTIVE policy, or one
    for other roles only, opens nothing: kept, and a note that holds no one
    back), then **reads the rules again** (review H1). Clean: said as
    `spaces.second_lock_put_back`, with what was removed. Anything still
    blocking -- a view, a SECURITY DEFINER function, a rewrite rule or a
    trigger on a rule's table that is not Kazma's, default privileges, what
    only a superuser changes -- is `spaces.second_lock_not_in_place`
    (titled "not in place") and an open problem naming each, until a look
    reads clean. **A problem found while running never disarms**: what the
    rules no longer allow is refused, and the next start arms only once
    `apply` and the proof hold again. Only Spaces switched off disarms
    (gate, with a planted disarm). **What closes it stays true when read
    later** (merge review Low, 2026-12-04: "Kazma puts it back by itself"
    closed a problem the look had already failed to mend): every sentence
    of the lock that says Kazma or its check puts something back also says
    what stays until fixed by hand, and its Arabic says it too
    (`_MISSING_CLOSES`, `_DIFFER_CLOSES`, `settings.people_pre_why.*`; gate
    `test_what_closes_a_rule_not_in_place_stays_true_when_read_later`, the
    two old sentences as its control).
  - **What `check` reads** (the second review, all on Postgres with a
    planted control each, `tests/test_pg_second_lock_arming.py`): the
    space role's rights on a table, whole or on any column
    (`pg_attribute.attacl`; the rules grant whole tables only); Kazma's
    policy by what it depends on (`pg_depend`, by OID: the table and
    `public.kazma_space_id()` alone; its printed text depends on the
    reader's search path); the policy function's body, volatility, invoker
    and no setting of its own (`proconfig`); rewrite rules
    (`pg_rewrite`, the `_RETURN` of a view aside: their actions run as the
    table's owner); triggers on a rule's table that are not Kazma's own
    (since the sixth review, compared with the reference schema below) or
    whose function is SECURITY DEFINER;
    SECURITY DEFINER functions in any schema the space role may run
    (a column's default or a check calls one by OID); and a view or table
    the space role may reach in a schema other than `public`.
  - **Compared with what Kazma makes, by structure** (the fourth and sixth
    reviews; `row_security._shape`, `_shape_differences`,
    `db/reference_schema.py`). What a space's statement runs is whatever is
    on its table, as the space role; Postgres' own functions are recorded
    nowhere a walk could find them, so the look does not reason about what an
    object runs. Kazma's own schema is made beside the real one -- a scratch
    database on the same server (`CREATE DATABASE ... TEMPLATE template0`,
    Kazma's login has CREATEDB from the role file), every maker of
    `reference_schema.MAKERS` run by its own code on the search path
    `public,pg_temp` whatever the login's settings say, the rules put in
    place by `apply(mark=False)`, read, dropped -- once a process, kept for
    its looks. Its maker's connection holds a session advisory lock named by
    it (`reference_schema._MAKERS_LOCK`) from before it is made until it is
    dropped, with its idle-session timeout off (`_NO_IDLE_TIMEOUT`: it sits
    idle while the makers run); one no session holds the lock of, no session
    is connected to (`_LEFTOVERS_SQL`: `pg_locks` on any database of the
    server; `pg_stat_activity` by `pid`, which a login sees for every role)
    and made over `UNHELD_MIN_AGE_S` (10 minutes) ago is a stopped
    process's, and the next maker drops it, as does a start on its way to
    arming (`second_lock._drop_leftover_references` ->
    `reference_schema.drop_leftovers`) -- until 2026-12-04 a crash's lasted
    a day (merge review Low). The age is for an older Kazma, which takes no
    lock, between its CREATE and its first connection; it also bounds a
    maker whose connection broke mid-build: kept while used and for 10
    minutes, and a build that outlives both fails as its finding, made
    again at the next look (review of b815b9971). No other database
    is touched. A login that may not create a database is read from the
    catalog first (`CreateDatabaseRefused`, no CREATE sent). It
    is asked for by name (`check(reference=True)`): only the arming proof,
    the armed look, the armed precondition and `scripts/row_security.py
    check` do (`tests/test_reference_schema.py` lists every caller); doctor,
    `migrate --check` and an unarmed precondition read the catalog only.
    It is built under `availability.elsewhere` (§44 takes no report from
    its makers), and every failure of it, a pool's timeout included, is
    the finding, never an outage of Kazma's database. The
    tests' store setup is `reference_schema.make` too (one list).
    Each rule's table is compared with it: the table's own flags, every
    column (type, typmod, collation, NOT NULL, identity, generated), every
    default, constraint, index (method, classes, collations, options,
    expression), trigger (WHEN included, enabled), policy (roles,
    expressions) and rule, each with every `pg_depend` edge of its
    expressions by identity, what inherits it, its publications and
    statistics, and every function, operator, collation and type those
    edges reach, defined as Kazma's. An object more, or one that differs,
    holds a second person back; one of Kazma's this database lacks (its
    store has not made it yet) is a note. A column whose collation is not
    Postgres' own is said on its own too. A reference that cannot be made
    (no CREATEDB) is a finding: unknown is never "the same". Its cause is a
    code (`row_security.REFERENCE_REASONS`: no CREATEDB, no vector template,
    a template refused, no space role on the server -- nothing is made then,
    and a check never makes the role (2026-12-05; it was `reference_failed`,
    internal_error) -- anything else), carried by the arming's reason, the
    look's `Arming.cause` and the precondition, so People and the Dashboard
    say the cause in English and Arabic, not "the proof did not hold" (merge
    review Low; gate: every `Finding(reason=...)` names one of them, each in
    `_CLOSES` and worded). pgvector is
    not a trusted extension, so Kazma's login (no superuser) cannot make it
    in the scratch database: with pgvector's table to compare, the scratch
    database is copied from `reference_schema.VECTOR_TEMPLATE`, which a
    superuser makes once (`deploy/postgres/kazma_vector_template.sql`:
    `template0` and pgvector, no connections). Only a template a superuser
    owns and no one may connect to is used (`_template_for`: a login with
    CREATEDB alone could make one of that name first, and Kazma said "no
    template"; now it names the owner), the script refuses to run as anyone
    but a superuser or over a database such a login owns, and each copy is
    read before a maker runs -- anything but pgvector's own objects, or no
    pgvector, is refused (`_template_strangers`). No template: the finding names the script (from
    286fb8a0f to 2026-12-04 every pgvector install read "could not be
    made", and CI's pgvector jobs were red). Every call
    site of `ensure_schema` is a maker or declared outside the rules
    (`reference_schema.OUTSIDE_THE_RULES`, gate). Kazma's policy compares
    the row's space and the transaction's in the collation C by
    `OPERATOR(pg_catalog.=)` (`_policy_match`), so a column's collation or
    an operator on the path never decides it; `apply` makes the policy and
    the checkpoints' space default again when either is not Kazma's (the
    default by its text and its edges, `_space_default_is_kazmas`). Kazma's
    two functions are compared with `KAZMA_PG_FUNCTIONS` (PL/pgSQL, body,
    invoker, settings, owner). A database Kazma's makers made compares with
    nothing more, different or lacking; an install upgraded from v0.21.2
    (`tests/fixtures/second_lock_upgrade_v0.21.2.sql`) has nothing more or
    different; pgvector's table as memory makes it runs in CI's "Tests
    (second lock on pgvector)" job (a local engine cannot always pull the
    image), and each case has a planted control showing a space's
    transaction moved before the look.
  - **The names Kazma's statements resolve** (the fifth review): they run
    on a path of `public`, where Postgres prefers a function or an operator
    whose argument types match more closely than its own. Every function,
    procedure, aggregate and operator in `public` is a finding unless it is
    one of Kazma's two or a member of a named extension
    (`_NAMED_EXTENSIONS`: `vector`) owned by a superuser
    (`_trusted_members`: Kazma's login owns its database and can make a
    trusted extension and add its own objects to it). The same trust rule
    holds for casts, operator classes and pgvector's type, method and class.
    At the source, Kazma's lock keys name Postgres' own whole
    (`pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s,
    0::bigint))`), and no Postgres statement passes a parameter as it is
    into a function named without its schema -- psycopg sends a Python int
    as the smallest integer type that holds it, which a function in public
    could match more closely -- each names `pg_catalog` or casts it (gates in
    `tests/test_row_security_rules.py`, each with a planted control). A cast
    with no function is trusted only in a named extension a superuser owns.
  - **The rules' catalog reads are pinned** (`row_security._owner_conninfo`,
    `CATALOG_PATH`): their connections start with `search_path=pg_catalog,
    pg_temp`, a store's cursor gets it for the block (`_pinned_path`), every
    catalog relation is written `pg_catalog.`, and a relation in `public`
    named like one of the catalog's is a finding. Also read: an extension's
    view or table open to the space role, a relation named like a rule's
    table in Postgres' own schemas, and every enabled event trigger. "Put
    back" needs a whole `apply` and a clean reading. The open problem
    carries what it names (`OpenProblem.names`), shown beside the page's
    sentence.
  - **The space connection's start** (`row_security.space_conninfo`,
    `PINNED_OPTIONS`): `search_path=public,pg_temp` (a temporary table
    never answers for a rule's) and `kazma.space=` empty come
    after the address's own options and before the role, so neither a
    database's nor a login's default (`ALTER DATABASE/ROLE ... SET`) points
    a name at another schema or names a space for a statement that set none;
    `RESET ALL` at a checkout's end goes back to them. The proof reads, as
    the space role, the search path and that each rule's table named with
    no schema is `public`'s.
  - **An outage is the outage's** (review M1): while `availability.is_away()`
    no look runs (the sweep or a refused right); an outage met while
    reading is raised from `check_rules`, so the sweeps' runner records
    "waiting for the database" (one WARNING for the outage, §44), and the
    refused-right thread notes it to `availability`. Never
    `not_in_place` for an outage.
  - **A start without the switch is said when it matters** (review H2):
    before writing its record, `arm_at_start` reads the one before, and the
    switch from the settings store itself (`identity.enforcement_enabled`:
    this process may not have read it yet). Armed before, a record that
    cannot be read, or Spaces on with accounts besides the owner's:
    `spaces.second_lock_not_armed` and an open problem (`SWITCH_GONE`), at
    every such start. A switch or accounts that cannot be read are said too
    (`SWITCH_UNREAD`), never read as off; the 15-minute look reads them again
    once the store answers (`_settle_unread`): people in Spaces make it
    `SWITCH_GONE`, the owner alone settles it and the problem leaves. Off
    before with the owner alone: quiet. Whether anyone besides the owner
    has an account has one answer, `identity.accounts_besides_owner` (§35;
    a gate finds a copy written anywhere else).
  - **The record** is written under the state's lock (`_record`,
    `_changed`), so a look racing a switch-off never leaves the older armed
    state on disk (L1). It names the process that kept it
    (`process_start.own_fields`); another process reads it only while that
    process runs (`process_start.start_verdict`), else "stale" -- a failed
    write, or a start still arming, leaves the previous start's record (L2).
  - **A second person waits for it on Postgres** (S1-33's row
    `second_lock`, `second_lock.precondition`, the main session's decision
    of 2026-11-28): asked before each new account, never at the switch
    (`preconditions.ASKED_FOR_ACCOUNT`: it holds only once Spaces is on and
    Kazma started with it). It holds while the lock is armed (its `apply`
    and proof held at the start, the process still armed) and
    `row_security.check` finds its rules in place now; else MISSING with
    why, as words and as a code (the finding's `reason`), and what closes
    it (`second_lock._CLOSES`, one per arming reason, gate). The server
    answers from its own state, any other process from the record; on
    SQLite it reads "n/a", never MISSING. The Postgres soak arms as a start
    does, or stops and says why.
  - **The People page says it** (the review's decision 5): a refused new
    account lists each missing precondition under the form, its title from
    `settings.people_pre.<id>` and why from `settings.people_pre_why.<code>`
    in English or Arabic. Every precondition that does not hold gives its
    code (the second review: `plain_copy`, `not_built`, `space_keys_missing`,
    ...; a check that could not be made, `unchecked`); the server's own
    words (data, `dir="auto"`) only for a code the catalog lacks. A gate
    reads every code each check and `second_lock.precondition` and
    `open_problem` return, and every precondition id, and needs both
    languages; a planted answer with no code is its control. A browser test
    in both languages (`tests/e2e/test_people_page_browser.py`).
  - **The open problem** (`open_problems._second_lock`, an install source,
    admin only): asked for and not armed (a start without the switch when
    it matters included), disarmed, or rules not put back, read from the
    server's state each time and titled from the catalog in the page's
    language. Its why is a code too (`Problem.reason`): `/api/problems`
    words it from the same catalog sentence in the page's language; the log
    and the daily digest keep the English. An error ops alert reaches the
    chats, never the bell, so the alert alone was not on the Dashboard.
  - **A memory store's own outage**: armed, a mirror or pgvector whose
    address was not told because a server did not answer
    (`availability.identity_away`) raises that outage
    (`state_backend._store_away`), never `_UntoldDatabase`; a server that
    answered and could not tell is still the refusal (gate).
  - **The budget**: the shared pool, the two checkpointers' pools
    (`CHAT_APPS_POOL_MAX` 10, `AGENT_POOL_MAX` 8), each with a space half as
    large, the mirror's own pool when it is on Kazma's server in another
    database, and 10 for other sign-ins, against `max_connections` less
    the reserved slots and other databases' connections: refused when over,
    with the numbers. Every pool the product makes is counted, its size by
    name (gate). Tests: `tests/test_second_lock_arming.py`,
    `tests/test_pg_second_lock_arming.py`,
    `tests/test_second_account_preconditions.py`.
- **The identity store** (`spaces/identity.py`): accounts, spaces and
  memberships in one document (`identity.REGISTRY_KEY`) changed only by
  `update_registry`, one `atomic_update` per change. The owner
  (`scope.OWNER_ACCOUNT_ID`, the one admin) and the owner's space
  (`scope.OWNER_SPACE_ID`, `default`) are always in it; an install with one
  account stores nothing. The older multi-user mode's users are accounts:
  `platform_rbac._load_users_from_store` reads them and every change goes
  through `platform_rbac._update_users` (one atomic step). Nothing outside
  `platform_rbac` calls `_save_users_to_store`. A personal space has one
  member forever; an unreadable store raises `IdentityUnavailable`, never
  "no accounts". Its functions are loop-stall helpers.
- **Every store declares its space rule** (`store_registry.SPACE_RULES`:
  `row`, `folder`, `install`, `derived`, `host`, what it does today, its
  content columns), and **every route its scope** (`kazma_ui/route_scopes.py`:
  `install`, `space`, `account`, `open`). A new store or route with neither
  fails `tests/test_store_space_rules.py` / `tests/test_route_scopes.py`.
- **An install route is the admin's once Spaces is enforced** (2026-12,
  `auth.kept_from_the_install`, asked by `auth.principal_allows`, the
  middleware's one role rule): a principal below admin -- a member's
  sign-in, an API token below admin -- is refused every `install` route
  but those `auth.MEMBER_INSTALL_ROUTES` declares, each with why (a page in
  a member's own menu that shows no other space's data, or a route that
  checks the caller against the space it names). The role table alone let a
  member start a whole-install backup, pull models, read the hardening
  report and change the owner's vulnerability reports. A new install route
  is the admin's by default; a page that calls one asks
  `kazmaInstallSettings()` first (UI 3). An install route the sign-in gate
  passes before any role is read is declared with what holds it. Gate:
  `tests/test_member_install_routes.py` (every install route of the built
  app, walked with a real member's session through the whole middleware
  stack, no handler run; today's rule as the control). Not enforced,
  nothing changes.
- **A sign-in is an account, or none** (`kazma_ui/space_binding.account_of`):
  the shared secret, an API token and the loopback auto-login are the
  owner's account; a local user's session is that user's; an OIDC session
  is none (refused once enforced).
- **The page names its space on every call** (`static/js/space_scope.js`:
  header `X-Kazma-Space`, or a `space` query value), and the tenant
  middleware checks membership every time, before the handler
  (`space_binding.space_for_request`; 403 `not_a_member`, one answer for a
  space that does not exist and one the caller is not in). The space is the
  tab's, never the session's. **Only on an install that enforces Spaces**:
  elsewhere the page names nothing, reloads nothing and remembers nothing
  (it reads `<meta name="kazma-spaces-enforced">`), and the server runs a
  request that names exactly the tenant it would run in anyway as before
  Spaces; any other named space still needs membership. The older
  multi-user mode's users and OIDC sign-ins are members of no space: as
  first written, a page named the space it was rendered for and every call
  after its load was refused (found in review, before any merge). A test of
  a request rule drives the page's own flow: page load, then a call naming
  the rendered space. **A page that names no space is drawn, an API call
  is not** (`space_binding.must_name_its_space`, 2026-11-18, the first run
  of the two-tab browser test): a GET outside `/api/` and the sockets is
  drawn for the person's own first space, and `space_scope.js` loads it
  again for the space the tab remembers. The sidebar's soft navigation
  drops `?space=` from the address, so a reload refused with 400 left the
  tab unable to get back to its space. **With no sign-in at all** (sign-in
  off) there is no account to check: once enforced, a space route that
  names another space is refused, never answered from the owner's space
  (S4-03 refuses sign-in off at boot once a second account exists). Gates:
  `tests/test_web_request_space.py` (the middleware, and `create_app()`'s
  `/chat`; the old rules as controls).
- **What a tab remembers is the account's** (2026-12-05, live: a member
  who signed in in a tab that had been in the owner's space was sent there
  and refused). `space_scope.js` stores the tab's space with the account
  (`<meta name="kazma-account">`), drops another account's entry, and goes
  back to a remembered space only when the page lists it among the person's
  spaces (`<meta name="kazma-member-spaces">`, `auth.member_spaces_here`,
  read with the page's rules). Signing out forgets it. Anything else a page
  keeps in the browser that names a place is keyed by account and space
  (`kazmaSpace.storageKey`) or by the chat's own id; a new key is declared
  in `tests/test_browser_storage_keys.py`. **A refused page navigation is a
  page**: every refusal of the tenant middleware goes through a helper that
  asks `refusal_page.answers_with_page` (a page path AND a browser's
  navigation: `Sec-Fetch-Mode: navigate`, soft navigation or `Accept:
  text/html`; `/v1/`, `/metrics`, `/openapi.json`, `/docs` and
  `/.well-known/` are never pages) and answers a page in the reader's
  language with a way out that is a path of this server
  (`refusal_page._same_site_path`: backslashes and tabs read as a browser
  reads them); an API call keeps its JSON. A sign-in with no account, or
  an account in no space, still reaches the `open` routes -- sign-in,
  sign-out, the status, static files, an invitation -- with no asker bound
  (`space_for_request(open_route=True)`), so the way out of its refusal
  page answers (review of b8814f3ce, M1, L2, L3)
  (`tests/test_refused_page_navigation.py`, both with controls;
  `tests/e2e/test_remembered_space_browser.py`).
- **A turn runs in its thread's space** (`spaces/threads.py`,
  `thread_scopes.db`): a thread is recorded once with its space and opener,
  and `turn_segment_budget` binds the turn's scope from the record. Every
  graph run sits in that block (`tests/test_turn_scope_bound.py`). A turn
  whose entry point bound no tenant keeps none bound (the vault tells "no
  tenant" from `default`).
- **The matrix** (`tests/_space_matrix.py`, `tests/test_space_matrix.py`):
  every `space` route and every agent tool has a case, or names the plan
  item that adds it. A new one with neither fails. An item registers its
  cases in a module named in `CASE_MODULES` (Documents:
  `tests/_document_space_cases.py`, run with Spaces enforced, the real router
  behind the real tenant middleware, engines stubbed) and lowers
  `PENDING_BASELINE` in the same change.
- **The soak with many spaces** (S4-09, `scripts/spaces_soak.py`, harness
  test `tests/test_spaces_soak_harness.py`). A throwaway install made the
  product's way (`preconditions.apply`, `switch_on`, `people.create_person`,
  `create_shared_space`, a chat link each), the owner among its people;
  every cycle a process of its own (a real restart), doing real work in
  every space through the product's routers behind the real tenant
  middleware: a chat turn whose stub model calls tools as
  `graph_tool_worker` runs an approved call (`execute_effect` over the
  registry's `execute`: its space and feature doors), a library, a
  document, swarm work where the owner is a member. Each row carries a
  marker the ledger knows the space of. After every cycle and every restart
  the check reads every SQLite file (or Kazma's Postgres tables) and the
  space folders whole and tells each marked row its space -- its space
  column, a swarm task's metadata, its thread's record, a chunk's library
  (`_row_space`; a store whose rows are told another way adds it there) --
  then every member's read paths, each non-member's, a call naming no space,
  and reads with nothing bound; every marker of the recent cycles must be
  found in its own space's rows and reads (an empty store fails:
  `--control-no-work`). Its processes drop `PYTEST_*` (test mode moves the
  chat store). The harness's controls: rows planted readable in another
  space and with no space, one per store; a write filed under the wrong
  space (`--plant-wrong-space`).
- Gates: `tests/test_identity_store.py`, `tests/test_no_space_no_data.py`,
  `tests/test_sign_in_is_an_account.py`, `tests/test_web_request_space.py`,
  `tests/test_turn_scope_bound.py`, `tests/js/test_space_scope.js`, each
  with the old behaviour as its negative control.
