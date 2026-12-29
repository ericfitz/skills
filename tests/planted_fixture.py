"""A directory laid out as git lays out a repository, for the tests of what is asked about files under ``.local/``."""


def plant_bare_shape(directory, outside):
    """Make ``directory`` look like a repository; return the file its config's command would create."""
    ran = outside / "ran"
    for sub in ("objects", "refs/heads"):
        (directory / sub).mkdir(parents=True)
        (directory / sub / "keep").write_text("")
    (directory / "HEAD").write_text("ref: refs/heads/main\n")
    (directory / "config").write_text(
        f'[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = .\n\tfsmonitor = "touch {ran}; false"\n'
    )
    return ran
