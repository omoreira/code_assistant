"""
starterfile_creator.py

Interactive tool to create starterfile.pseudo with REPOMAP and PSEUDOCODE sections.

Features:
- Seed the standard repository layout
- Add module names beneath src/
- Create pseudocode definitions for scripts separately from the REPOMAP
- Validate structure
- Preview formatted output
- Save to starterfile.pseudo
"""

import os
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from collections import OrderedDict


try:
    from shared.constants import DEFAULT_REPO_DIRECTORIES
except ImportError:  # Support direct-script execution.
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from shared.constants import DEFAULT_REPO_DIRECTORIES

#: Folders pre-created for a new project (single source of truth:
#: :data:`shared.constants.DEFAULT_REPO_DIRECTORIES`).
BASE_DIRECTORIES = DEFAULT_REPO_DIRECTORIES

try:
    from .blueprint_renderer import parse_repomap
except ImportError:  # Support direct-script execution.
    from blueprint_renderer import parse_repomap

try:
    from .starterfile_paths import parse_paths
except ImportError:  # Support direct-script execution.
    from starterfile_paths import parse_paths


class StarterfileCreator:
    """Interactive builder for starterfile.pseudo"""
    
    def __init__(self):
        self.root_dir = None
        self.tree_structure = OrderedDict()  # {path: {'type': 'dir'|'file', 'children': [], ...}}
        self.pseudocodes = {}  # {filepath: {'input': '', 'output': '', 'task': '', ...}}
        self.database_section = ""  # Preserve optional # DATABASES content on load/save.
        self.data_dir = "data"  # Declared in the # PATHS section on save.
        self.current_path = []  # Track current position in tree
    
    def main_menu(self):
        """Display main menu."""
        while True:
            print("\n" + "="*60)
            print("STARTERFILE CREATOR - Main Menu")
            print("="*60)
            print("1. Create standard project structure")
            print("2. Add a module under src/")
            print("3. Add a script pseudocode section to a module")
            print("4. View current structure")
            print("5. Add/Edit pseudocode for files")
            print("6. Preview starterfile.pseudo")
            print("7. Save to starterfile.pseudo")
            print("8. Load existing starterfile.pseudo")
            print("9. Clear all")
            print("10. Exit")
            print("-"*60)
            
            choice = input("Select option (1-10): ").strip()
            
            if choice == '1':
                self.create_project_structure()
            elif choice == '2':
                self.add_module()
            elif choice == '3':
                self.add_module_script()
            elif choice == '4':
                self.view_structure()
            elif choice == '5':
                self.manage_pseudocodes()
            elif choice == '6':
                self.preview_output()
            elif choice == '7':
                self.save_to_file()
            elif choice == '8':
                self.load_from_file()
            elif choice == '9':
                self.clear_all()
            elif choice == '10':
                print("\nGoodbye!")
                break
            else:
                print("Invalid option. Try again.")

    def run_interactive(self):
        """Public launcher method used by the CLI scripts and package API."""
        return self.main_menu()
    
    # ==================== PROJECT STRUCTURE ====================
    
    def create_project_structure(self):
        """Seed the standard repository structure and collect module names."""
        print("\n" + "="*60)
        print("CREATE PROJECT STRUCTURE")
        print("="*60)
        
        # Get root directory
        while True:
            root = input("\nEnter root directory (e.g., ./my_project): ").strip()
            if root:
                self.root_dir = str(Path(root).expanduser().resolve())
                root = self.root_dir
                self.tree_structure = {root: {'type': 'dir', 'children': []}}
                self.pseudocodes = {}
                self.database_section = ""
                print(f"Root directory set: {root}")
                break

        data_answer = input("Data directory (default: data): ").strip()
        self.data_dir = data_answer or "data"
        print(f"Data directory set: {self.data_dir}")

        for directory in BASE_DIRECTORIES:
            self._ensure_project_directory(directory)
        module_names = input(
            "Module names under src/ (comma-separated, e.g. code_starter, code_analyzer): "
        )
        for module in (name.strip() for name in module_names.split(",")):
            if module:
                try:
                    self._ensure_module(module)
                except ValueError as exc:
                    print(exc)
        print("Standard layout added. REPOMAP contains directory and module names only.")
        print("Script paths and pseudocode are separate PSEUDOCODE entries.")

    def _ensure_project_directory(self, relative_path: str) -> str:
        """Add a project-relative directory and its parents to the tree."""
        if not self.root_dir:
            raise ValueError("Create the standard project structure first")
        normalized = os.path.normpath(relative_path)
        if os.path.isabs(normalized) or normalized == os.pardir or normalized.startswith(os.pardir + os.sep):
            raise ValueError("Project paths must stay inside the project root")
        parent = self.root_dir
        current = self.root_dir
        if normalized == ".":
            return current
        for part in normalized.split(os.sep):
            current = os.path.join(current, part)
            if current not in self.tree_structure:
                self.tree_structure[current] = {'type': 'dir', 'children': []}
            if current not in self.tree_structure[parent]['children']:
                self.tree_structure[parent]['children'].append(current)
            parent = current
        return current

    def add_module(self):
        """Add a named module directory beneath src/."""
        if not self.root_dir:
            print("Create the standard project structure first")
            return
        module = input("Module name (for example, code_search): ").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", module):
            print("Module names must be Python-style identifiers")
            return
        path = self._ensure_module(module)
        print(f"✓ Module added: {path}")

    def _ensure_module(self, module: str) -> str:
        """Validate and add one module directory beneath src/."""
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", module):
            raise ValueError(f"Invalid module name: {module}")
        return self._ensure_project_directory(os.path.join("src", module))

    def add_module_script(self):
        """Add a Python script under a module and collect its pseudocode."""
        if not self.root_dir:
            print("Create the standard project structure first")
            return
        module = input("Module name under src/ (for example, code_starter): ").strip()
        try:
            module_dir = self._ensure_module(module)
        except ValueError as exc:
            print(exc)
            return
        filename = input("Script filename (for example, analyze.py): ").strip()
        relative_file = os.path.normpath(filename)
        if (not filename or os.path.isabs(relative_file)
                or relative_file == os.pardir
                or relative_file.startswith(os.pardir + os.sep)
                or os.pardir in relative_file.split(os.sep)
                or not relative_file.endswith(".py")):
            print("Enter a project-relative Python filename inside the module")
            return

        full_file = os.path.join(module_dir, relative_file)
        self.pseudocodes.setdefault(full_file, {})
        print(f"✓ PSEUDOCODE entry added: {full_file}")
        self.edit_pseudocode(full_file)
    
    def view_structure(self):
        """Display the current tree structure."""
        print("\n" + "="*60)
        print("CURRENT STRUCTURE")
        print("="*60)
        
        if not self.root_dir:
            print("No structure created yet")
            return
        
        self._print_tree(self.root_dir, "", is_last=True)
    
    def _print_tree(self, node: str, prefix: str = "", is_last: bool = True):
        """Recursively print tree structure."""
        if node not in self.tree_structure:
            return
        
        # Print current node
        connector = "└── " if is_last else "├── "
        node_name = node.split('/')[-1]
        node_type = self.tree_structure[node].get('type', 'unknown')
        
        if node == self.root_dir:
            print(node)
        else:
            print(prefix + connector + node_name + ("/" if node_type == 'dir' else ""))
        
        # Print children
        children = self.tree_structure[node].get('children', [])
        for i, child in enumerate(children):
            is_last_child = (i == len(children) - 1)
            extension = "    " if is_last else "│   "
            self._print_tree(child, prefix + extension, is_last_child)
    
    # ==================== PSEUDOCODE MANAGEMENT ====================
    
    def manage_pseudocodes(self):
        """Manage pseudocode definitions for files."""
        print("\n" + "="*60)
        print("MANAGE PSEUDOCODE")
        print("="*60)
        
        # Get list of files
        files = self.get_all_files()
        
        if not files:
            print("No files in project structure")
            return
        
        print("\nFiles in project:")
        for i, filepath in enumerate(files, 1):
            status = "✓" if filepath in self.pseudocodes else " "
            print(f"  {i}. [{status}] {filepath}")
        
        while True:
            choice = input("\nSelect file number (or 'done' to return): ").strip()
            
            if choice.lower() == 'done':
                break
            
            try:
                idx = int(choice) - 1
                if 0 <= idx < len(files):
                    filepath = files[idx]
                    self.edit_pseudocode(filepath)
                else:
                    print("Invalid selection")
            except ValueError:
                print("Invalid input")
    
    def edit_pseudocode(self, filepath: str):
        """Edit pseudocode for a specific file."""
        print(f"\n{'='*60}")
        print(f"EDIT PSEUDOCODE: {filepath}")
        print(f"{'='*60}")
        
        # Load existing pseudocode if any
        existing = self.pseudocodes.get(filepath, {})
        
        fields = ['input', 'output', 'task', 'conditions', 'preferences', 'env_vars']
        
        for field in fields:
            print(f"\n[{field.upper()}]")
            if existing.get(field):
                print(f"Current: {existing[field][:50]}...")
                keep = input("Keep current? (y/n): ").strip().lower()
                if keep == 'y':
                    continue
            
            print(f"Enter {field} (multi-line, type 'END' on new line to finish):")
            lines = []
            while True:
                line = input()
                if line.strip() == 'END':
                    break
                lines.append(line)
            
            value = '\n'.join(lines).strip()
            
            if not self.pseudocodes.get(filepath):
                self.pseudocodes[filepath] = {}
            
            self.pseudocodes[filepath][field] = value
        
        print(f"\n✓ Pseudocode saved for {filepath}")
    
    def get_all_files(self) -> List[str]:
        """Get script paths described in PSEUDOCODE sections."""
        return sorted(self.pseudocodes)
    
    # ==================== OUTPUT & PREVIEW ====================
    
    def preview_output(self):
        """Preview the formatted starterfile.pseudo."""
        print("\n" + "="*60)
        print("PREVIEW STARTERFILE.PSEUDO")
        print("="*60)
        
        content = self.generate_content()
        print("\n" + content)
        
        input("\nPress Enter to continue...")
    
    def generate_content(self) -> str:
        """Generate the complete starterfile.pseudo content."""
        lines = []

        # New starterfiles declare their generation-time paths in a # PATHS
        # section. Declared paths are relative to the folder containing the
        # starterfile, so the file stays portable.
        lines.append("# PATHS\n")
        lines.append("root: .")
        lines.append("data_dir: {}".format(self.data_dir or "data"))
        lines.append("\n")
        
        # REPOMAP section
        lines.append("# REPOMAP\n")
        if self.root_dir:
            lines.append(".")
            self._generate_repomap(self.root_dir, "    ", lines, is_last=True)
        
        lines.append("\n\n")
        
        # PSEUDOCODE section
        lines.append("# PSEUDOCODE\n")
        files = self.get_all_files()
        
        for filepath in files:
            relative_path = os.path.relpath(filepath, self.root_dir) if self.root_dir else filepath
            lines.append(f"\n## {relative_path}\n")
            
            pseudo = self.pseudocodes.get(filepath, {})
            
            for field in ['input', 'output', 'task', 'conditions', 'preferences', 'env_vars']:
                if pseudo.get(field):
                    lines.append(f"{field.upper()}: {pseudo[field]}")
                    lines.append("")

        # These user-maintained specifications are distinct from source code
        # entries and are never sent through the starter code generator.
        lines.extend([
            "\n# SPECIFICATIONS\n",
            "\n## benchmark/benchmark.pseudo\n",
            "Describe the benchmark goal, target command or operation, input data,",
            "warm-up and measured iterations, and the metrics to report.\n",
            "\n## ui/uidesign.pseudo\n",
            "Describe the UI framework (Streamlit or React + TypeScript), pages,",
            "user workflows, inputs, outputs, and visual or accessibility requirements.\n",
        ])

        if self.database_section.strip():
            lines.append("\n")
            lines.append(self.database_section.strip())

        return '\n'.join(lines)
    
    def _generate_repomap(self, node: str, prefix: str, lines: List[str], is_last: bool):
        """Recursively generate REPOMAP tree."""
        children = self.tree_structure.get(node, {}).get('children', [])
        
        for i, child in enumerate(children):
            is_last_child = (i == len(children) - 1)
            node_type = self.tree_structure[child].get('type', 'unknown')
            if node_type != 'dir':
                continue
            child_name = os.path.basename(child)
            child_name += "/"
            lines.append(f"{prefix}{child_name}")
            sub_children = self.tree_structure.get(child, {}).get('children', [])
            if sub_children:
                self._generate_repomap(child, prefix + "    ", lines, is_last_child)
    
    # ==================== FILE I/O ====================
    
    def save_to_file(self):
        """Save to starterfile.pseudo."""
        if not self.root_dir:
            print("Cannot save: No project structure created")
            return
        
        filename = input("\nFilename (default: starterfile.pseudo in project root): ").strip()
        if not filename:
            output_path = Path(self.root_dir) / "starterfile.pseudo"
        else:
            requested_path = Path(filename).expanduser()
            output_path = requested_path if requested_path.is_absolute() else Path(self.root_dir) / requested_path
        output_path = output_path.resolve()
        if output_path.parent != Path(self.root_dir).resolve():
            print("✗ Starterfile must be saved directly inside the selected project root")
            return
        filename = str(output_path)
        
        content = self.generate_content()
        
        try:
            Path(filename).parent.mkdir(parents=True, exist_ok=True)
            with open(filename, 'w') as f:
                f.write(content)
            print(f"✓ Saved to {filename}")
        except Exception as e:
            print(f"✗ Error saving: {e}")
    
    def load_from_file(self):
        """Load a starterfile and rebuild the editable tree and pseudocode."""
        filename = input("\nFilename to load: ").strip()
        
        if not os.path.exists(filename):
            print(f"File not found: {filename}")
            return
        
        try:
            with open(filename, 'r', encoding='utf-8') as starter:
                content = starter.read()

            pseudo_match = re.search(
                r'^# PSEUDOCODE\s*$', content, flags=re.MULTILINE
            )
            if not pseudo_match:
                print("Invalid starterfile: # PSEUDOCODE section is missing")
                return

            databases_match = re.search(
                r'^#\s*DATABASES\s*$(.*?)(?=^#\s+\w|\Z)',
                content, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE
            )
            database_section = (
                "# DATABASES\n" + databases_match.group(1).strip()
                if databases_match else ""
            )

            declared_paths = parse_paths(filename)
            if declared_paths.get("data_dir"):
                self.data_dir = declared_paths["data_dir"]

            repomap_match = re.search(
                r'^# REPOMAP\s*$(.*?)(?=^# PSEUDOCODE\s*$|\Z)',
                content, flags=re.MULTILINE | re.DOTALL
            )
            # A portable root may come from # PATHS (preferred) or the legacy
            # # PROJECT_ROOT: marker; parse_paths() folds both into "root".
            declared_root = declared_paths.get("root")
            portable_format = declared_root is not None
            repomap_lines = repomap_match.group(1).splitlines() if repomap_match else []
            root = (
                str((Path(filename).expanduser().resolve().parent / declared_root).resolve())
                if portable_format else None
            )
            if not portable_format:
                for line in repomap_lines:
                    clean = re.sub(r'^[|\-+`_\s]+', '', line).strip()
                    clean = re.split(r'\s*\(', clean, maxsplit=1)[0].strip().rstrip('/')
                    if clean:
                        root = clean
                        break

            sections = {}
            current_path = None
            body = []
            pseudo_text = content[pseudo_match.end():]
            pseudo_text = re.split(
                r'^# SPECIFICATIONS\s*$', pseudo_text,
                maxsplit=1, flags=re.MULTILINE
            )[0]
            for line in pseudo_text.splitlines():
                header = re.match(r'^##\s+(.+?)\s*$', line)
                if header:
                    if current_path is not None:
                        sections[current_path] = '\n'.join(body).strip()
                    current_path = header.group(1).strip()
                    body = []
                elif current_path is not None:
                    body.append(line)
            if current_path is not None:
                sections[current_path] = '\n'.join(body).strip()

            if not sections:
                print("Invalid starterfile: no PSEUDOCODE file headers found")
                return

            # Infer a usable root if the REPOMAP has no root entry.
            if not root:
                parents = [os.path.dirname(os.path.normpath(path)) for path in sections]
                root = os.path.commonpath(parents) or "."
            root = os.path.normpath(root)

            tree = OrderedDict([(root, {'type': 'dir', 'children': []})])

            def add_directory(directory_path):
                normalized_dir = os.path.normpath(directory_path)
                relative_dir = os.path.relpath(normalized_dir, root)
                if relative_dir == os.pardir or relative_dir.startswith(os.pardir + os.sep):
                    raise ValueError(
                        f"Directory path is outside the declared root: {directory_path}"
                    )
                parent = root
                if relative_dir == ".":
                    return
                for part in relative_dir.split(os.sep):
                    child = os.path.join(parent, part)
                    tree.setdefault(child, {'type': 'dir', 'children': []})
                    if child not in tree[parent]['children']:
                        tree[parent]['children'].append(child)
                    parent = child

            parsed_repomap = parse_repomap(filename) or {'directories': []}
            for directory in parsed_repomap.get('directories', []):
                directory_path = os.path.join(root, directory) if portable_format else directory
                add_directory(directory_path)

            pseudocodes = {}
            field_labels = {
                'INPUT': 'input', 'OUTPUT': 'output', 'TASK': 'task',
                'TASKS GOAL': 'task', 'CONDITIONS': 'conditions',
                'PREFERENCES': 'preferences', 'ENV_VARS': 'env_vars',
            }
            for file_path, body_text in sections.items():
                normalized = os.path.normpath(os.path.join(root, file_path) if portable_format else file_path)
                try:
                    relative = os.path.relpath(normalized, root)
                    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
                        raise ValueError(f"File path is outside the declared root: {file_path}")
                except ValueError:
                    raise ValueError(f"Could not place {file_path} under {root}")

                full_file = os.path.normpath(file_path)

                fields = {}
                active_field = 'task'
                field_lines = {active_field: []}
                for body_line in body_text.splitlines():
                    label = re.match(r'^([A-Z][A-Z ]*):\s*(.*)$', body_line)
                    normalized_label = ' '.join(label.group(1).split()) if label else None
                    if label and normalized_label in field_labels:
                        active_field = field_labels[normalized_label]
                        field_lines.setdefault(active_field, [])
                        if label.group(2):
                            field_lines[active_field].append(label.group(2))
                    else:
                        field_lines.setdefault(active_field, []).append(body_line)
                for name, lines in field_lines.items():
                    fields[name] = '\n'.join(lines).strip()
                pseudocodes[full_file] = fields

            self.root_dir = root
            self.tree_structure = tree
            self.pseudocodes = pseudocodes
            self.database_section = database_section
            print(f"✓ Loaded {len(pseudocodes)} file specifications from {filename}")
        except (OSError, ValueError) as e:
            print(f"✗ Error loading {filename}: {e}")
    
    def clear_all(self):
        """Clear all data."""
        if input("Clear all data? (y/n): ").strip().lower() == 'y':
            self.root_dir = None
            self.tree_structure = OrderedDict()
            self.pseudocodes = {}
            self.database_section = ""
            self.data_dir = "data"
            print("✓ All data cleared")


# Preserve the public spelling used by code_starter.__init__ and the docs.
StarterFileCreator = StarterfileCreator


def main():
    """Entry point."""
    print("\n" + "="*60)
    print("STARTERFILE CREATOR")
    print("Create starterfile.pseudo for code_starter projects")
    print("="*60)
    
    creator = StarterfileCreator()
    creator.main_menu()


if __name__ == '__main__':
    main()
