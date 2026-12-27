"""The run protocol embedded in every chaos plan: six steps the executing agent follows."""

RUN_PROTOCOL: list[dict] = [
    {
        "step": 1,
        "id": "identify_environment",
        "title": "Identify the environment",
        "instruction": (
            "Before anything else, read the names and metadata of the environment you are connected to "
            "(account id and alias, region, cluster or context, database endpoints) and show them to the user "
            "beside environment_profile. Ask the user for every environment_profile field that is null or empty; "
            "never fill one from the repository. Do not proceed until the user states explicitly that this is a "
            "test environment. This plan does not detect production; the user's statement is the only check."
        ),
    },
    {
        "step": 2,
        "id": "baseline",
        "title": "Baseline",
        "instruction": (
            "Before each injection, observe normal behavior: confirm that the scenario's expected signals are "
            "currently quiet. If a signal is not quiet, do not inject; tell the user. Then choose the injection "
            "method (for a scenario whose no_injection_method is true, the method the user confirms under step 3) "
            "and fill in the scenario's restore_state: the method (the class of one of the scenario's "
            "injection_methods), and how to return to this baseline after the fault (the value, definition or "
            "state the method changes, or where that is recorded; never a credential or secret value). Do not "
            "inject until restore_state is filled in."
        ),
    },
    {
        "step": 3,
        "id": "one_fault_at_a_time",
        "title": "One fault at a time",
        "instruction": (
            "Inject the fault of one scenario only, using one of its injection_methods and preferring one "
            "whose reversible is true. Never touch a resource listed in environment_profile.do_not_touch. A "
            "scenario whose no_injection_method is true lists no method and has no restore procedure: propose "
            "a method (including how it will be restored) and get the user's explicit confirmation before "
            "injecting, or skip the scenario."
        ),
    },
    {
        "step": 4,
        "id": "observe_and_judge",
        "title": "Observe and judge",
        "instruction": (
            "While the fault is active, compare what you observe with the scenario's expected_signals. Judge by "
            "pass_criterion: basis target means every expected signal must be observed; basis current means record "
            "what is observed, because signals whose source is remediation are target state. Fill in the "
            "scenario's result."
        ),
    },
    {
        "step": 5,
        "id": "restore_and_verify",
        "title": "Restore and verify",
        "instruction": (
            "Reverse the fault with the method's restore step, using what the scenario's restore_state "
            "records, then follow verify_steps and confirm recovery before starting the next scenario. If "
            "recovery cannot be verified, stop and tell the user."
        ),
    },
    {
        "step": 6,
        "id": "confirm_irreversible",
        "title": "Irreversible actions need confirmation",
        "instruction": (
            "Before any action that looks irreversible (dropping a table, deleting objects from a bucket, "
            "deleting a resource), and before using any injection method whose reversible is false, get the "
            "user's explicit confirmation for that action."
        ),
    },
]
