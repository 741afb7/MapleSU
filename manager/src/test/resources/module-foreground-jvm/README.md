# Boot foreground lifecycle JVM regression

Run after preparing the pinned host dependencies:

```sh
python tools/prepare_host_dependencies.py
python manager/src/test/resources/module-foreground-jvm/run.py --out /path/to/results
```

The runner compiles the actual `LiteModuleBootService`, dispatch owner, mode policy,
and deadline. Android foreground/start/destroy callbacks and root/module effects are
explicit boundary fixtures; preparation and deadline use actual JVM worker threads.
Each scenario uses a new JVM so static dispatch state is isolated.

Coverage includes initial promotion, duplicate starts during work, accepted starts
between worker completion/timeout and Service destruction, ownership coalescing,
failed preparation retry only after destruction and Activity resume, background-start
deferral, mode changes, legacy notification promotion, cancellation, and the existing
deadline/lifecycle regressions. The original Service source can be replayed with
`--service-source` to check the red counterpart of the same scenarios.
