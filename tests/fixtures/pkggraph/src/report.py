"""Imports the direct dependency of the frozen package-graph example. Parsed by pkggraph.py, never run."""

import example_client


def report():
    return example_client.fetch()
