import ast
import glob
import os
import shutil
from contextlib import contextmanager
from typing import TypeGuard, cast

import toml

playwright_version = os.environ.get("playwright_version", "").removeprefix("v")
patchright_version = os.environ.get("patchright_version")
patchright_core_version = os.environ.get("patchright_core_version")

if not playwright_version or not patchright_version or not patchright_core_version:
    raise RuntimeError("playwright_version, patchright_core_version, and patchright_version must be set")


@contextmanager
def patch_tree(file_path: str):
    """Parses a file of playwright-python and writes it back after the block patched its tree."""
    file_path = f"playwright-python/{file_path}"
    with open(file_path) as f:
        tree = ast.parse(f.read())
    yield tree
    with open(file_path, "w") as f:
        f.write(ast.unparse(ast.fix_missing_locations(tree)))


def find(node, *names):
    """Returns the class or function definition at the path of names, e.g. find(tree, "Frame", "evaluate")."""
    for name in names:
        node = next(child for child in node.body if getattr(child, "name", None) == name)
    return node


def add_argument(function, argument: str) -> str:
    """Adds a keyword-only argument like "timeout: float = 0" to the function and returns its name."""
    arguments = cast(ast.FunctionDef, ast.parse(f"def _(*, {argument}): pass").body[0]).args
    function.args.kwonlyargs += arguments.kwonlyargs
    function.args.kw_defaults += arguments.kw_defaults
    return arguments.kwonlyargs[0].arg


def add_option(method, argument: str, protocol_name: str, forwarded_with: str) -> None:
    """Adds the argument and passes it to every call that passes forwarded_with, to channel calls by its protocol name."""
    name = add_argument(method, argument)
    for node in ast.walk(method):
        if isinstance(node, ast.Call) and any(keyword.arg == forwarded_with for keyword in node.keywords):
            keyword = protocol_name if "_channel." in ast.unparse(node.func) else name
            node.keywords.append(ast.keyword(arg=keyword, value=ast.Name(id=name)))


def add_dict_entry(dict_node: ast.Dict, key: str, value: str) -> None:
    dict_node.keys.append(ast.Constant(value=key))
    dict_node.values.append(ast.parse(value, mode="eval").body)


def has_key(node: ast.AST, key: str) -> TypeGuard[ast.Dict]:
    return isinstance(node, ast.Dict) and any(
        isinstance(key_node, ast.Constant) and key_node.value == key for key_node in node.keys
    )


# Package Build
with open("playwright-python/DRIVER_VERSION", "w") as f:
    f.write(f"{patchright_core_version}\n")

# Adding _repo_version.py (Might not be intended but fixes the build)
with open("playwright-python/playwright/_repo_version.py", "w") as f:
    f.write(f"version = '{patchright_version}'")

# Patching scripts/build_driver.py
# The driver is the published patchright-core package instead of a build of .upstream/.
with patch_tree("scripts/build_driver.py") as tree:
    find(tree, "build_playwright_core").body = ast.parse("""\
tgz = work_dir / "patchright-core.tgz"
download(f"https://registry.npmjs.org/patchright-core/-/patchright-core-{commit}.tgz", tgz)
with tarfile.open(tgz, "r:gz") as tar:
    members = [m for m in tar.getmembers() if m.name == "package" or m.name.startswith("package/")]
    if not members:
        raise SystemExit(f"No package/ entries found in {tgz.name}")
    _extract_members(tar, work_dir, members)
tgz.unlink()
return work_dir / "package"
""").body
    build_function = find(tree, "build")
    build_function.body = [node for node in build_function.body if ast.unparse(node) != "upstream.require_checkout()"]
    for node in ast.walk(build_function):
        if isinstance(node, ast.Call) and ast.unparse(node) == "upstream.read_pin()":
            node.func = ast.Name(id="read_pin")
            node.args.append(ast.Constant(value="DRIVER_VERSION"))

# Patching pyproject.toml
with open("playwright-python/pyproject.toml") as f:
    pyproject = toml.load(f)

project = pyproject["project"]
project["name"] = "patchright"
project["description"] = "Undetected Python version of the Playwright testing and automation library."
project["authors"] = [{"name": "Microsoft Corporation, patched by github.com/Kaliiiiiiiiii-Vinyzu/"}]

urls = project["urls"]
urls["homepage"] = "https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python"
urls.pop("Release notes", None)
urls["Release history"] = "https://pypi.org/project/patchright/#history"
urls["Bug Reports"] = "https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python/issues"
urls["Source Code"] = "https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python"
urls["Playwright source"] = f"https://github.com/microsoft/playwright-python/tree/v{playwright_version}"
urls["Patchright core"] = f"https://www.npmjs.com/package/patchright-core/v/{patchright_core_version}"

del project["scripts"]["playwright"]
project["scripts"]["patchright"] = "patchright.__main__:main"
project["entry-points"]["pyinstaller40"]["hook-dirs"] = "patchright._impl.__pyinstaller:get_hook_dirs"

setuptools = pyproject["tool"]["setuptools"]
setuptools["packages"] = [package.replace("playwright", "patchright", 1) for package in setuptools["packages"]]
setuptools["exclude-package-data"] = {
    package.replace("playwright", "patchright", 1): files
    for package, files in setuptools["exclude-package-data"].items()
}
pyproject["tool"]["setuptools_scm"] = {"version_file": "patchright/_repo_version.py"}

with open("playwright-python/pyproject.toml", "w") as f:
    toml.dump(pyproject, f)

# Patching setup.py
with patch_tree("setup.py") as tree:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.startswith("playwright/driver")
        ):
            node.value = node.value.replace("playwright", "patchright", 1)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "setup":
            node.keywords.append(ast.keyword(arg="version", value=ast.Constant(value=patchright_version)))

# Patching playwright/_impl/__pyinstaller/hook-playwright.{async,sync}_api.py
for hook_file in glob.glob("playwright/_impl/__pyinstaller/hook-playwright.*_api.py", root_dir="playwright-python"):
    with patch_tree(hook_file) as tree:
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "playwright":
                node.value = "patchright"
    # PyInstaller finds hooks by the module name in their file name.
    os.rename(
        f"playwright-python/{hook_file}",
        f"playwright-python/{hook_file.replace('hook-playwright.', 'hook-patchright.')}",
    )

# Options
# isolated_context: User evaluations run in an isolated world by default, False runs them in the main world.
# focus_control: Opt out of Patchright's focus emulation.
ISOLATED_CONTEXT_METHODS = {
    "Page": ["evaluate", "evaluate_handle", "eval_on_selector", "eval_on_selector_all", "wait_for_function"],
    "Frame": ["evaluate", "evaluate_handle", "eval_on_selector", "eval_on_selector_all", "wait_for_function"],
    "ElementHandle": ["eval_on_selector", "eval_on_selector_all"],
    "Worker": ["evaluate", "evaluate_handle"],
    "JSHandle": ["evaluate", "evaluate_handle"],
    "Locator": ["evaluate", "evaluate_handle", "evaluate_all", "wait_for_function"],
}
ISOLATED_CONTEXT_COMMANDS = {
    "Frame": [
        "evaluateExpression",
        "evaluateExpressionHandle",
        "evalOnSelector",
        "evalOnSelectorAll",
        "waitForFunction",
    ],
    "JSHandle": ["evaluateExpression", "evaluateExpressionHandle"],
    "ElementHandle": ["evalOnSelector", "evalOnSelectorAll"],
    "Worker": ["evaluateExpression", "evaluateExpressionHandle"],
}
FOCUS_CONTROL_METHODS = {
    "Browser": ["new_context", "new_page"],
    "BrowserType": ["launch_persistent_context"],
}
IMPL_FILES = {
    "Browser": "browser.py",
    "BrowserType": "browser_type.py",
    "Page": "page.py",
    "Frame": "frame.py",
    "ElementHandle": "element_handle.py",
    "Worker": "worker.py",
    "JSHandle": "js_handle.py",
    "Locator": "locator.py",
}
# The argument, its protocol name, the keyword of the calls it is forwarded with, and the methods that get it.
OPTIONS = [
    ("isolated_context: bool = True", "isolatedContext", "expression", ISOLATED_CONTEXT_METHODS),
    ("focus_control: bool | None = None", "focusControl", "no_viewport", FOCUS_CONTROL_METHODS),
]

# Patching playwright/_impl/{class}.py
for argument, protocol_name, forwarded_with, methods in OPTIONS:
    for class_name, method_names in methods.items():
        with patch_tree(f"playwright/_impl/{IMPL_FILES[class_name]}") as tree:
            for method_name in method_names:
                add_option(find(tree, class_name, method_name), argument, protocol_name, forwarded_with)

# Patching playwright/_impl/browser_context.py
# The client sends the context options by their protocol names.
with patch_tree("playwright/_impl/browser_context.py") as tree:
    context_params = next(
        node.value for node in find(tree, "prepare_browser_context_params").body if isinstance(node, ast.AnnAssign)
    )
    add_dict_entry(context_params, "focusControl", 'options.get("focus_control")')

# Patching playwright/{async,sync}_api/_generated.py
for api in ("async_api", "sync_api"):
    with patch_tree(f"playwright/{api}/_generated.py") as tree:
        for argument, protocol_name, forwarded_with, methods in OPTIONS:
            for class_name, method_names in methods.items():
                for method_name in method_names:
                    add_option(find(tree, class_name, method_name), argument, protocol_name, forwarded_with)

# Patching the generated protocol files
# Mirror the protocol additions of the driver, as the client validates the parameters and drops unknown ones.
with patch_tree("playwright/_impl/protocol_channels.py") as tree:
    channel_parameters = [
        (find(tree, f"{interface}Channel", command), "isolatedContext")
        for interface, commands in ISOLATED_CONTEXT_COMMANDS.items()
        for command in commands
    ]
    channel_parameters += [
        (node, "focusControl")
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and any(arg.arg == "noDefaultViewport" for arg in node.args.args)
    ]
    for method, name in channel_parameters:
        add_argument(method, f"{name}: bool | None = None")
        add_dict_entry(next(node for node in ast.walk(method) if isinstance(node, ast.Dict)), name, name)

with patch_tree("playwright/_impl/protocol/validator.py") as tree:
    isolated_context_schemes = {
        f"scheme['{interface}{command[0].upper()}{command[1:]}Params']"
        for interface, commands in ISOLATED_CONTEXT_COMMANDS.items()
        for command in commands
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) in isolated_context_schemes:
            add_dict_entry(
                next(child for child in ast.walk(node.value) if isinstance(child, ast.Dict)),
                "isolatedContext",
                "t_optional(t_boolean)",
            )
        if has_key(node, "noDefaultViewport"):
            add_dict_entry(node, "focusControl", "t_optional(t_boolean)")

with patch_tree("playwright/_impl/_protocol.py") as tree:
    protocol_commands = next(
        node.value for node in tree.body if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "COMMANDS"
    )
    for interface, commands in zip(protocol_commands.keys, protocol_commands.values, strict=True):
        for command, command_parameters in zip(commands.keys, commands.values, strict=True):
            if command.value in ISOLATED_CONTEXT_COMMANDS.get(interface.value, []):
                add_dict_entry(command_parameters, "isolatedContext", "'boolean?'")
    for node in ast.walk(tree):
        if has_key(node, "noDefaultViewport"):
            add_dict_entry(node, "focusControl", "'boolean?'")

# Bug Fixes
# Patching playwright/_impl/frame.py
# Wait for the URL again if the navigation already happened before waiting for it.
with patch_tree("playwright/_impl/frame.py") as tree:
    find(tree, "Frame", "wait_for_url").body[-1:] = ast.parse("""\
try:
    await self.wait_for_navigation(url=url, wait_until=wait_until, timeout=timeout)
except Exception:
    if url_matches(self._page.context._options.get("baseURL") if self._page else None, self.url, url):
        await self.wait_for_load_state(state=wait_until, timeout=timeout)
        return
    raise
""").body

# Patching playwright/_impl/client_helper.py
# Do not append a sourceURL comment to scripts, as in the Patchright Node client.
with patch_tree("playwright/_impl/client_helper.py") as tree:
    find(tree, "add_source_url_to_script").body = ast.parse("return source").body

# Patching playwright/_impl/network.py
# Request.all_headers() raises TargetClosedError once the page was closed, as in the Patchright Node client.
with patch_tree("playwright/_impl/network.py") as tree:
    errors_import = next(
        node for node in tree.body if isinstance(node, ast.ImportFrom) and node.module == "playwright._impl.errors"
    )
    errors_import.names.append(ast.alias(name="TargetClosedError"))
    find(tree, "Request", "all_headers").body = ast.parse("""\
headers = await self._actual_headers()
page = self._safe_page()
if page and page._close_was_called:
    raise TargetClosedError()
return headers.headers()
""").body

# Patching playwright/_impl/browser_context.py
# Patchright always dispatches dialog events to the client, which dismisses them when there is no listener.
# Mark that as internal, so it does not create a trace entry.
with patch_tree("playwright/_impl/browser_context.py") as tree:
    channel_owner_import = next(
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "playwright._impl.channel_owner"
    )
    channel_owner_import.names.append(ast.alias(name="ApiCallOptions"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func) == "fire_and_forget"
            and ast.unparse(node.args[0]).startswith(("dialog.accept(", "dialog.dismiss("))
        ):
            node.args[0] = ast.parse(
                f"dialog_object._wrap_api_call(lambda _: {ast.unparse(node.args[0])}, ApiCallOptions(internal=True))",
                mode="eval",
            ).body

# Package Rename
# Patching the imports of every python file
for python_file in glob.glob("playwright/**/*.py", root_dir="playwright-python", recursive=True):
    with patch_tree(python_file) as tree:
        imports_package = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("playwright"):
                        alias.name = alias.name.replace("playwright", "patchright", 1)
                        if alias.asname is None:
                            imports_package = True
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("playwright"):
                node.module = node.module.replace("playwright", "patchright", 1)

        # `import playwright...` binds the name `playwright`, which is now `patchright`
        if imports_package:
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id == "playwright":
                    node.id = "patchright"

os.rename("playwright-python/playwright", "playwright-python/patchright")

# Use the README of Patchright for the release
shutil.copyfile("README.md", "playwright-python/README.md")
