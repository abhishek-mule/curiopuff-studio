"""Adapters: the only code allowed to talk to the outside world.

An adapter receives an already-approved manifest. It never decides whether
something may happen — the gate did that. Each adapter exposes:

    dry_run(manifest)  -> payload          # no network, ever
    publish(manifest)  -> receipt          # one external side effect
    resume(manifest)   -> receipt          # continue an interrupted attempt
"""
