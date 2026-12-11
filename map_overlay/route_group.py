from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import tempfile

import numpy as np

from .annotations import AnnotationEdits
from .project import Project


INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(eq=False)
class Region:
    project: Project | None = None
    path: Path | None = None
    dirty: bool = False
    seed: np.ndarray | None = None
    edits: AnnotationEdits | None = None


@dataclass
class RouteGroup:
    folder: Path
    regions: list[Region] = field(default_factory=list)

    @classmethod
    def create(cls, parent, name):
        name = name.strip()
        if (not name or name.endswith('.') or INVALID_NAME.search(name) or Path(name).is_reserved()):
            raise ValueError("请输入有效的区域组文件夹名称。")
        folder = Path(parent).resolve(strict=True) / name
        folder.mkdir()
        return cls(folder)

    @classmethod
    def load(cls, path):
        folder = Path(path).resolve(strict=True)
        regions = []
        for file in sorted(folder.iterdir(), key=lambda path: (path.name.casefold(), path.name)):
            if file.suffix.lower() != '.routepack' or not file.is_file() or file.is_symlink():
                continue
            try:
                regions.append(Region(Project.load(file), file))
            except Exception as exc:
                raise ValueError(f"无法打开 {file.name}：{exc}") from exc
        return cls(folder, regions)

    def available_path(self, name):
        name = INVALID_NAME.sub('_', name).strip(' .')[:100].rstrip(' .') or '未命名区域'
        if Path(name).is_reserved():
            name = '_' + name
        path = self.folder / (name + '.routepack')
        suffix = 2
        while path.exists() or path.is_symlink():
            path = self.folder / f'{name} ({suffix}).routepack'
            suffix += 1
        return path

    def copy_region(self, source):
        source = Path(source)
        if source.suffix.lower() != '.routepack':
            raise ValueError("请选择 .routepack 区域文件。")
        fd, temporary = tempfile.mkstemp(dir=self.folder, suffix='.tmp')
        os.close(fd)
        temporary = Path(temporary)
        try:
            shutil.copyfile(source, temporary)
            project = Project.load(temporary)
            destination = self.available_path(source.stem)
            temporary.rename(destination)
        finally:
            temporary.unlink(missing_ok=True)
        region = Region(project, destination)
        self.regions.append(region)
        return region

    def save(self):
        saved = 0
        for region in self.regions:
            if not region.dirty:
                continue
            path = region.path or self.available_path(region.project.name)
            try:
                region.project.save(path, replace=region.path is not None)
            except Exception as exc:
                raise ValueError(f"无法保存 {path.name}：{exc}") from exc
            region.path = path
            region.dirty = False
            saved += 1
        return saved
