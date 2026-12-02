"""Evals: known problems replayed against the configured model, and the result scored.

A scenario (`scenarios/*.json`, shipped inside the package) describes containers, metric
samples, log lines, what starts the check and what a good answer contains. The runner seeds a
throwaway data directory, serves the scenario through a stand-in for Docker, runs the real
investigation code against the AI provider, and scores each expectation. Nothing here touches
the real database or Docker.
"""
