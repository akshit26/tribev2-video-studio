"""Include Studio's runtime resources beside its standalone Python modules."""
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildStudio(build_py):
    def run(self):
        super().run()
        assets = [Path(name) for name in (
            "SCRIPT_PERSONAS.md", "script_personas.json", "script_examples.json", "script_library.json"
        )]
        for pattern in ("*.html", "*.css", "*.js"):
            assets.extend(Path("web").glob(pattern))
        for asset in assets:
            destination = Path(self.build_lib) / asset
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.copy_file(str(asset), str(destination))


setup(cmdclass={"build_py": BuildStudio})
