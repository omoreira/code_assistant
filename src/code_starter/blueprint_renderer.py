"""
blueprint_renderer.py

Scans the starterfile.pseudo and creates empty directories defined in REPOMAP.

INPUT: starterfile.pseudo
OUTPUT: "success" or "fail"

TASK:
    1. Parse starterfile.pseudo to extract REPOMAP
    2. Create directories as defined in REPOMAP
    3. Ignore file entries and tree glyphs
    4. Return status message
"""

import os
import re
from pathlib import Path
from typing import Dict, List, Tuple

try:
    from shared import repomap_lines as rl
except ImportError:  # Support direct-script execution.
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from shared import repomap_lines as rl


def parse_repomap(filepath: str) -> Dict[str, List[str]]:
    """
    Parse starterfile.pseudo to extract REPOMAP section.
    Handles tree-style directory structure.
    
    Returns dict with structure:
    {
        'directories': ['./code_assistant', './code_assistant/code_starter', ...],
        'files': ['repo/config/defaults.yaml', ...]
    }

    ``directories`` is sorted and de-duplicated; ``files`` keeps document order.
    A file entry (a name with a suffix and no trailing ``/``) never becomes a
    parent directory.
    """
    try:
        with open(filepath, 'r') as f:
            content = f.read()
        
        # Extract the REPOMAP section, which ends at the next top-level
        # section header (e.g. # DATABASES, # PSEUDOCODE, # SPECIFICATIONS).
        repomap_match = re.search(r'# REPOMAP\n(.*?)(?=\n#\s+\w|\Z)', content, re.DOTALL)
        if not repomap_match:
            return {'directories': [], 'files': []}

        repomap_content = repomap_match.group(1)

        directories = []
        files = []
        current_dir_stack = []  # Track directory nesting level
            
        # shared.repomap_lines owns the line dialect: the leading run of
        # whitespace, box-drawing glyphs (│ ├ └ ─) and ASCII connectors (| + ` -)
        # counts as indentation and never as part of the name.
        for entry in rl.parse_lines(repomap_content):
            # Adjust directory stack based on indentation
            while len(current_dir_stack) > entry.level:
                current_dir_stack.pop()

            full_path = (
                '/'.join(current_dir_stack) + '/' + entry.name
                if current_dir_stack else entry.name
            )
            if entry.is_file:
                # A file entry names a file to create (its placeholder, see
                # code_starter.skeleton). It never becomes a parent directory.
                if full_path not in files:
                    files.append(full_path)
                continue
            if full_path not in directories:
                directories.append(full_path)
            current_dir_stack.append(entry.name)

        return {
            'directories': sorted(set(directories)),  # Remove duplicates and sort
            'files': files,
        }
    
    except Exception as e:
        print(f"Error parsing REPOMAP: {e}")
        return None


def create_blueprint(
    repomap: Dict[str, List[str]], project_root: str = "."
) -> Tuple[bool, str]:
    """
    Create directories from REPOMAP. REPOMAP file entries are ignored.
    
    Returns (success: bool, message: str)
    """
    if not repomap or 'directories' not in repomap:
        return False, "Invalid REPOMAP structure"
    
    created_dirs = []
    skipped_dirs = []
    project_root = Path(project_root).resolve()
    
    # Create directories
    for dir_path in repomap['directories']:
        try:
            full_path = (project_root / dir_path).resolve()
            full_path.relative_to(project_root)
            if not full_path.exists():
                full_path.mkdir(parents=True, exist_ok=True)
                created_dirs.append(dir_path)
            else:
                skipped_dirs.append(dir_path)
        except Exception as e:
            return False, f"Failed to create directory {dir_path}: {e}"
    
    # Generate success message
    message = f"""
Blueprint creation completed successfully!

Created Directories ({len(created_dirs)}):
{chr(10).join(f'  ✓ {d}' for d in created_dirs) if created_dirs else '  (none)'}

Skipped Directories ({len(skipped_dirs)}):
{chr(10).join(f'  - {d}' for d in skipped_dirs) if skipped_dirs else '  (none)'}

REPOMAP file entries: placeholders are created by code_starter.skeleton
"""
    
    return True, message


class BlueprintRenderer:
    """Small object-oriented wrapper around the REPOMAP directory renderer."""

    def __init__(self, source_file: str = "starterfile.pseudo"):
        self.source_file = source_file
        self._repomap = None

    def parse_blueprint(self) -> Dict[str, List[str]]:
        """Parse REPOMAP and return its directory entries."""
        self._repomap = parse_repomap(self.source_file)
        return self._repomap

    def render_blueprint(self, output_dir: str = ".") -> str:
        """Create REPOMAP directories below output_dir and return its path."""
        repomap = self._repomap or self.parse_blueprint()
        root = Path(output_dir).resolve()
        success, message = create_blueprint(repomap, project_root=str(root))
        if not success:
            raise OSError(message)
        return str(root)

    def get_directory_tree(self) -> Dict[str, List[str]]:
        """Return the parsed REPOMAP data, parsing it on first use."""
        return self._repomap or self.parse_blueprint()


def main():
    """
    Main entry point for blueprint renderer.
    """
    starterfile = 'starterfile.pseudo'
    
    print(f"[blueprint_renderer] Reading {starterfile}...")
    
    if not os.path.exists(starterfile):
        print(f"FAIL: {starterfile} not found")
        return "fail"
    
    # Parse REPOMAP
    repomap = parse_repomap(starterfile)
    if not repomap:
        print("FAIL: Could not parse REPOMAP")
        return "fail"
    
    print(f"Found {len(repomap['directories'])} directories to create")
    
    # Create blueprint
    success, message = create_blueprint(repomap)
    print(message)
    
    return "success" if success else "fail"


if __name__ == '__main__':
    result = main()
    print(f"\n[Result]: {result}")
