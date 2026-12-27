import ast
import os
import re

# The tests are line by line ports of the upstream tests: tests/{async,sync}/{page,library}/test_<spec>.py,
# named test_<upstream id>_<title>, so the skips below mirror the fixme entries of the Patchright driver.
files_to_skip = [
    # Console Domain Disabled
    "test_console.py",
    "test_page_event_console.py",
    "test_page_event_pageerror.py",
    "test_workers.py",
    # https://github.com/Kaliiiiiiiiii-Vinyzu/patchright/issues/31
    "test_route_web_socket.py",
]

CONSOLE = "Console CDP domain is disabled in Patchright, so console events/messages are not reliably available."
WEB_ERROR = "Console CDP domain is disabled in Patchright, so PageError/WebError semantics differ from upstream."
BINDINGS = "Patchright installs exposed bindings once it discovers an execution context, so init scripts at document start cannot call them."

# Upstream test ids (or python test names) to skip, with the reason.
tests_to_skip = {
    # Console Domain Disabled
    "BC_032": CONSOLE,
    "BC_033": CONSOLE,
    "BC_034": CONSOLE,
    "BC_035": CONSOLE,
    "BC_036": CONSOLE,
    "BC_043": WEB_ERROR,
    "BC_044": WEB_ERROR,
    "CD_054": CONSOLE,
    "CK_054": CONSOLE,
    "CL_017": CONSOLE,
    "CL_081": CONSOLE,
    "CL_083": CONSOLE,
    "CR_025": CONSOLE,
    "CR_026": CONSOLE,
    "CR_048": CONSOLE,
    "DV_019": CONSOLE,
    "FC_026": CONSOLE,
    "GE_008": CONSOLE,
    "HE_013": CONSOLE,
    "IS_011": CONSOLE,
    "JH_020": CONSOLE,
    "LC_010": CONSOLE,
    "NA_073": CONSOLE,
    "NA_085": CONSOLE,
    "OO_024": CONSOLE,
    "PA_016": CONSOLE,
    "RO_157": CONSOLE,
    "RO_158": CONSOLE,
    "RO_159": CONSOLE,
    "SS_061": CONSOLE,
    "SS_062": CONSOLE,
    "SS_063": CONSOLE,
    "TR_039": CONSOLE,
    "TR_040": CONSOLE,
    "TR_041": CONSOLE,
    "TZ_006": CONSOLE,
    "WA_024": CONSOLE,
    "WA_025": CONSOLE,
    "WO_029": CONSOLE,
    "test_call_sync_method_after_playwright_close_with_own_loop": CONSOLE,
    "test_console_event_should_work_with_context_manager": CONSOLE,
    "test_console_repr": CONSOLE,
    "test_should_work_with_playwright_context_managers": CONSOLE,
    "test_sync_expect_event_should_survive_exception_raised_by_signal_handler": CONSOLE,
    "test_sync_should_survive_exception_raised_by_signal_handler_while_event_handler_blocks": CONSOLE,
    "test_worker_should_report_console_event": CONSOLE,
    # Init Script Timing
    "EF_007": BINDINGS,
    "EF_026": BINDINGS,
    "IS_025": BINDINGS,
    "PO_025": BINDINGS,
    "PO_026": BINDINGS,
    "PO_023": "Init scripts reach a popup once its target resumes, after window.open() already returned the in-process window.",
    # https://github.com/Kaliiiiiiiiii-Vinyzu/patchright/issues/31
    "HA_109": "WebsocketRoutes do not work in Patchright.",
    "HA_110": "WebsocketRoutes do not work in Patchright.",
    "HA_111": "WebsocketRoutes do not work in Patchright.",
    "MC_012": "WebsocketRoutes do not work in Patchright.",
    # Patchright Behaviour
    "MC_011": "Patchright removes the bindings controller with the bindings, so a removed binding fails with a different error.",
    "EH_024": "Patchright builds the preview of main world handles in the utility world, so it arrives a few round trips later.",
    "AT_008": "Patchright removes sourceURL-style script wrapping for stealth, so stack source paths differ.",
    "PA_018": "Patchright intentionally disables automation fingerprinting.",
    "SS_002": "Patchright does not hide the caret by default, hiding it writes to the style attribute of inputs.",
    "SS_004": "Patchright does not hide the caret by default, hiding it writes to the style attribute of inputs.",
    "ST_014": "Patchright keeps third-party storage partitioning enabled like regular Chrome, so third-party frames do not see unpartitioned storage state.",
    "ST_015": "Patchright keeps third-party storage partitioning enabled like regular Chrome, so third-party frames do not see unpartitioned storage state.",
    "test_should_collect_sources": "Patchright rewrites the test sources, so the collected sources differ.",
    # Environment
    "LO_193": "Chromium serializes the outline shorthand width first, with or without Patchright.",
}

# Upstream test ids that upstream expects to fail on Chromium, but pass with Patchright.
tests_passing_on_chromium = [
    # Patchright reports the Set-Cookie headers of fulfilled responses.
    "NE_047",
    "RO_113",
]

# Methods that take isolated_context.
ISOLATED_CONTEXT_METHODS = (
    "evaluate",
    "evaluate_handle",
    "evaluate_all",
    "eval_on_selector",
    "eval_on_selector_all",
    "wait_for_function",
)


def process_file(file_path):
    # Edit the source at the AST positions, so the comments and line numbers stay as upstream ported them.
    # ast columns are UTF-8 byte offsets, so the source is edited as bytes.
    with open(file_path, "rb") as f:
        source = f.read()

    file_tree = ast.parse(source)
    line_starts = [0]
    for line in source.splitlines(keepends=True):
        line_starts.append(line_starts[-1] + len(line))
    edits = []

    def offset(lineno, col_offset):
        return line_starts[lineno - 1] + col_offset

    def replace_node(node, text):
        edits.append((offset(node.lineno, node.col_offset), offset(node.end_lineno, node.end_col_offset), text))

    imports_playwright = any(
        isinstance(node, ast.Import)
        and any(alias.name.startswith("playwright") and alias.asname is None for alias in node.names)
        for node in ast.walk(file_tree)
    )
    needs_pytest_import = False

    for node in ast.walk(file_tree):
        # `import playwright` binds the name `playwright`, which is now `patchright`
        if imports_playwright and isinstance(node, ast.Name) and node.id == "playwright":
            replace_node(node, "patchright")

        # Add isolated_context=False to every evaluation, the upstream tests expect them in the main world
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ISOLATED_CONTEXT_METHODS
            and not any(keyword.arg == "isolated_context" for keyword in node.keywords)
        ):
            last_argument = (node.args + node.keywords)[-1]
            position = offset(last_argument.end_lineno, last_argument.end_col_offset)
            edits.append((position, position, ", isolated_context=False"))

        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
            continue

        # test_SE_163_should_work_in_main_and_isolated_world -> SE_163, other tests are skipped by their name
        match = re.match(r"test_([A-Z]+_\d+)_", node.name)
        upstream_id = match[1] if match else node.name

        # Add the skip marker above the decorators of skipped tests
        reason = tests_to_skip.get(upstream_id)
        if reason:
            first_line = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            position = offset(first_line, 0)
            edits.append((position, position, f"{' ' * node.col_offset}@pytest.mark.skip(reason={reason!r})\n"))
            needs_pytest_import = True

        # Drop Chromium from the expected failures that Patchright fixes
        if upstream_id in tests_passing_on_chromium:
            for statement in node.body:
                if isinstance(statement, ast.If) and "chromium" in ast.unparse(statement.test):
                    conditions = statement.test.values if isinstance(statement.test, ast.BoolOp) else [statement.test]
                    conditions = [condition for condition in conditions if "chromium" not in ast.unparse(condition)]
                    if conditions:
                        replace_node(statement.test, " or ".join(ast.unparse(condition) for condition in conditions))
                    else:
                        # Remove the whole lines of the `if` statement
                        end = source.index(b"\n", offset(statement.end_lineno, statement.end_col_offset)) + 1
                        edits.append((offset(statement.lineno, 0), end, ""))

    # Apply the edits from the end, so the offsets of the earlier ones stay valid
    for start, end, text in sorted(edits, reverse=True):
        source = source[:start] + text.encode() + source[end:]
    source = source.decode()

    # Rename Playwright Imports to Patchright, also in scripts executed by subprocesses
    source = re.sub(r"\b(from|import) playwright\b", r"\1 patchright", source)

    if needs_pytest_import and not re.search(r"^import pytest$", source, re.M):
        source = "import pytest\n" + source

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(source)


def main():
    for root, _, files in os.walk("tests"):
        for file in files:
            file_path = os.path.join(root, file)

            # Delete skipped test files
            if file in files_to_skip:
                os.remove(file_path)
                continue

            if file.endswith(".py"):
                process_file(file_path)


if __name__ == "__main__":
    main()
