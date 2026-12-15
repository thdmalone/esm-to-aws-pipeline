from platform import system
from pathlib import Path
from os import remove
from dataclasses import dataclass
from typing import Union, Optional
from datetime import datetime

from pandas import read_csv, concat

from esm_aws_pipe.utils import (
    ensure_dir,
    read_yaml,
    write_yaml,
    save_json,
    load_json,
    DT_FORMAT,
)
from esm_aws_pipe.core.provenance import ProcessMetadata, load_metadata

from esm_aws_pipe.core.config import ProjectConfig, DEFAULT_CFG


@dataclass()
class CliCommandText:
    proj_path: Union[str, Path]

    opening_msg: str = (
        "This file contains fully formatted CLI commands with proper OS-sensitive syntax. You can copy and paste the entire line into the terminal and update parameters as needed.\n\n"
    )

    general_section: str = "\t[General]\n"
    modular_section: str = "\t[Modular]\n"
    comprehensive_section: str = "\t[Comprehensive]\n"

    modular_commands = ["eta manifest", "eta compress", "eta upload"]

    def __post_init__(self):
        # normalize path
        pp = Path(self.proj_path) if isinstance(self.proj_path, str) else self.proj_path
        self.proj_path = str(pp.absolute())

    def format_text(self, path_quotations: bool = False):

        formatted_proj_path = (
            f'"{self.proj_path}"' if path_quotations else self.proj_path
        )

        formatted_mod_commands = "\n".join(
            [f"{c} --p {formatted_proj_path}" for c in self.modular_commands]
        )

        return (
            self.opening_msg
            + self.modular_section
            + formatted_mod_commands
            + "\n\n"
            + self.comprehensive_section
            + f"eta run --p {formatted_proj_path}"
        )


@dataclass
class ProcessingRun:
    root: Path
    export_filepaths: Optional[list[Path]] = None

    def __post_init__(self):
        if isinstance(self.export_filepaths, list) and not self.esm_export.exists():
            # load and save combined export data to
            loaded_exports = [read_csv(f) for f in self.export_filepaths]
            concat(loaded_exports, axis=0, ignore_index=True).to_csv(self.esm_export)

    @property
    def run_id(self) -> str:
        return self.root.name

    @property
    def project(self) -> Path:
        return self.root.parent

    @property
    def groups_dir(self) -> Path:
        return self.root / "groups"

    @property
    def esm_export(self) -> Path:
        return self.root / "esm_export.csv"

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.csv"

    @property
    def metadata_file(self) -> Path:
        return self.root / "run_metadata.json"

    @property
    def shareable_links(self) -> Path:
        return self.root / "s3_sharelinks.csv"

    def get_metadata(self) -> ProcessMetadata:
        """Create metadata object, or load an existing one"""
        # NOTE log load/creation decision
        if self.metadata_file.exists():
            return load_metadata(self.metadata_file, self.project)

        return ProcessMetadata(
            run_id=self.run_id,
            save_path=self.metadata_file,
            project_path=self.project,
        )


@dataclass
class Project:
    root: Path

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def config(self) -> Path:
        return self.root / "config.yml"

    @property
    def run_metadata_file(self) -> Path:
        return self.root / "run_metadata.json"

    @property
    def cli_commands_file(self) -> Path:
        return self.root / "cli_commands.txt"

    def _get_new_multi_req_run_count(self) -> int:
        return len([d for d in self.runs_dir.iterdir() if "MR-" in d.name]) + 1

    def init_run(self, exports: list[Path]) -> ProcessingRun:

        # determine run name
        if len(exports) > 1:
            run_name = f"MR-{self._get_new_multi_req_run_count()}"

        else:
            run_name = exports[0].stem

        run_path = self.runs_dir / run_name

        if run_path.exists():
            raise FileExistsError(f"A run already exists with this name: {run_name}")

        # create new subdir for the run then move the ESM export
        ensure_dir(run_path)
        new_run = ProcessingRun(run_path, export_filepaths=exports)
        ensure_dir(new_run.groups_dir)

        # start metadata
        metadata = {
            "run_id": run_path.name,
            "created": datetime.now().strftime(DT_FORMAT),
            "project": self.root.name,
            "export_files": [e.stem for e in exports],
        }
        save_json(new_run.metadata_file, metadata)

        for fp in exports:
            remove(fp)

        return new_run

    def load_run(self, batch_id: str) -> ProcessingRun:
        run_path = self.runs_dir / batch_id
        if not run_path.exists():
            raise FileNotFoundError(
                f"This batch has not been processed before. Run `manifest` for this batch first."
            )

        # NOTE additional structural validation
        return ProcessingRun(run_path)

    def load_config(self) -> ProjectConfig:
        cfg = read_yaml(self.config)

        # flatten values
        flattened_cfg = {}
        for v in cfg.values():
            flattened_cfg.update(**v)

        return ProjectConfig(**flattened_cfg)


def init_project(root: Path) -> Project:
    """Define a new project"""

    proj = Project(root)

    ensure_dir(proj.exports_dir)
    ensure_dir(proj.runs_dir)

    write_yaml(proj.config, DEFAULT_CFG.to_dict())

    # handle cli_commands.txt formatting (including OS-sensitive syntax)
    cli_helper = CliCommandText(proj_path=proj.root)
    with open(proj.cli_commands_file, "w") as f:
        req_quotations = system() == "Windows"
        f.write(cli_helper.format_text(path_quotations=req_quotations))

    return proj


def load_project(root: Path) -> Project:
    if not root.exists():
        raise FileNotFoundError(f"Path does not exist")

    if not root.is_dir():
        raise ValueError(f"Expected a path to a directory")

    # validate structure
    for dirname in ("exports", "runs"):
        dir = root / dirname
        if not dir.exists() and not dir.is_dir():
            raise FileNotFoundError(
                f"Invalid project strucutre: Missing the {dirname} directory"
            )

    if not (root / "config.yml").exists():
        raise FileNotFoundError(
            f"Invalid project strucutre: Missing config file in {root}"
        )

    return Project(root)
