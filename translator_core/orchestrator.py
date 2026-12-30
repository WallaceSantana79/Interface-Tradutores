from __future__ import annotations

from pathlib import Path

from .models import JobResult
from . import godot_core
from .renpy_core import (
    MAP_FILENAME as RENPY_MAP,
    PLACEHOLDERS_FILENAME as RENPY_PLACEHOLDERS,
    TRANSLATIONS_FILENAME as RENPY_TRANSLATIONS,
    carregar_placeholders_global as renpy_load_placeholders,
    carregar_traducoes_global as renpy_load_translations,
    _legacy_spacing_tail as renpy_legacy_spacing_tail,
    new_sources_from_plan as renpy_new_sources_from_plan,
    exportar_renpy,
    importar_renpy,
    resolve_renpy_portuguese_dir,
)
from .rpgm_core import (
    MAP_FILENAME as RPGM_MAP,
    PLACEHOLDERS_FILENAME as RPGM_PLACEHOLDERS,
    TRANSLATIONS_FILENAME as RPGM_TRANSLATIONS,
    carregar_dados_globais as rpgm_load_translations,
    carregar_placeholders as rpgm_load_placeholders,
    describe_rpgm_data_dir,
    exportar_rpgm,
    importar_rpgm,
    resolve_rpgm_data_dir,
    rpgm_export_uses_only_memory,
    detectar_versao_rpgm,
    RGSS_VERSIONS,
)
from .unity_core import (
    MAP_FILENAME as UNITY_MAP,
    PLACEHOLDERS_FILENAME as UNITY_PLACEHOLDERS,
    TRANSLATIONS_FILENAME as UNITY_TRANSLATIONS,
    carregar_dados_globais as unity_load_translations,
    carregar_placeholders as unity_load_placeholders,
    describe_unity_data_dir,
    exportar_unity,
    importar_unity,
    resolve_unity_data_dir,
)

ENGINE_RENPY = "renpy"
ENGINE_RPGM = "rpgm"
ENGINE_UNITY = "unity"
ENGINE_BUZZ = "buzz"


def normalize_engine(engine: str) -> str:
    raw = (engine or "").strip().lower().replace("'", "")
    if raw in {"renpy", "ren py", "ren-py"}:
        return ENGINE_RENPY
    if raw in {"rpgm", "rpg maker", "rpgmaker"}:
        return ENGINE_RPGM
    if raw in {"unity"}:
        return ENGINE_UNITY
    if raw in {"buzz", "legenda", "legendas", "subtitle", "subtitles"}:
        return ENGINE_BUZZ
    return raw


def engine_workspace_dir(engine: str, workspace_root: str | Path) -> Path:
    normalized = normalize_engine(engine)
    return Path(workspace_root) / normalized


def _validate_project_directory(engine: str, project_dir: Path, renpy_language: str = "portuguese") -> JobResult:
    if not project_dir.exists() or not project_dir.is_dir():
        return JobResult(False, f"Pasta de projeto inválida: {project_dir}")

    if engine == ENGINE_RENPY:
        try:
            tl_portuguese = resolve_renpy_portuguese_dir(project_dir, renpy_language)
        except ValueError as exc:
            return JobResult(False, str(exc))
        if tl_portuguese is None:
            return JobResult(
                False,
                f"Não encontrei a pasta de tradução Ren'Py '{renpy_language}' em game/tl/. "
                "No launcher Ren'Py, selecione o projeto e use Generate Translations com esse nome. "
                "Se usou outro nome, informe-o em Configurações.",
            )
        has_files = any(p.is_file() for p in tl_portuguese.rglob("*.rpy"))
        if not has_files:
            return JobResult(
                False,
                f"A pasta de tradução '{renpy_language}' não contém arquivos .rpy. Gere as traduções no launcher Ren'Py.",
            )
    elif engine == ENGINE_RPGM:
        version = detectar_versao_rpgm(project_dir)
        if version in RGSS_VERSIONS:
            from .vxace_core import validation_message

            if reason := validation_message(Path(project_dir)):
                return JobResult(False, reason)
            return JobResult(True, f"Projeto {version} com dados soltos.")
        data_dir = resolve_rpgm_data_dir(project_dir)
        if data_dir is None:
            return JobResult(
                False,
                "Pasta RPGM inválida: não encontrei .json em www/data, data, Files/data ou na pasta selecionada.",
            )
        data_desc = describe_rpgm_data_dir(project_dir, data_dir)
        return JobResult(True, f"Pasta RPGM válida. Pasta de dados: {data_desc}.")
    elif engine == ENGINE_UNITY:
        data_dir, data_warnings = resolve_unity_data_dir(project_dir)
        if data_dir is None:
            message = "Pasta Unity inválida: não encontrei pasta *_Data na raiz selecionada."
            if data_warnings:
                message += " " + " ".join(data_warnings)
            return JobResult(False, message)
        data_desc = describe_unity_data_dir(project_dir, data_dir)
        return JobResult(True, f"Pasta Unity válida. Pasta de dados: {data_desc}.", warnings=data_warnings)
    elif engine == "godot":
        try:
            return JobResult(True, f"Godot {godot_core.describe(project_dir)}.")
        except (OSError, ValueError) as exc:
            return JobResult(False, str(exc))
    else:
        return JobResult(False, f"Engine não suportada: {engine}")

    return JobResult(True, "Pasta válida.")


def exportar(
    engine: str,
    project_dir: str | Path,
    workspace_dir: str | Path,
    *,
    use_translation_memory: bool = True,
    renpy_language: str = "portuguese",
    allow_identity_conflict: bool = False,
    renpy_excluded_folders: list[str] | None = None,
    rpgm_safe_only: bool = False,
    rpgm_plugin_labels: bool = False,
    rpgm_use_translation_memory: bool = False,
) -> JobResult:
    normalized = normalize_engine(engine)
    project = Path(project_dir)
    workspace = engine_workspace_dir(normalized, workspace_dir)

    valid = _validate_project_directory(normalized, project, renpy_language)
    if not valid.success:
        return valid

    if normalized == ENGINE_RENPY:
        return exportar_renpy(project, workspace, use_translation_memory=use_translation_memory, language=renpy_language, allow_identity_conflict=allow_identity_conflict, excluded_folders=renpy_excluded_folders)
    if normalized == ENGINE_RPGM:
        return exportar_rpgm(project, workspace, safe_only=rpgm_safe_only, plugin_labels=rpgm_plugin_labels,
                             use_translation_memory=rpgm_use_translation_memory)
    if normalized == ENGINE_UNITY:
        return exportar_unity(project, workspace)
    if normalized == "godot":
        return godot_core.exportar_godot(project, workspace, use_translation_memory=use_translation_memory)
    return JobResult(False, f"Engine não suportada: {engine}")


def pre_validar_importacao(
    engine: str,
    project_dir: str | Path,
    workspace_dir: str | Path,
    translated_txt_path: str | Path,
    *,
    renpy_language: str = "portuguese",
) -> JobResult:
    normalized = normalize_engine(engine)
    project = Path(project_dir)
    translated = Path(translated_txt_path)
    workspace = engine_workspace_dir(normalized, workspace_dir)

    valid_project = _validate_project_directory(normalized, project, renpy_language)
    if not valid_project.success:
        return valid_project

    if not translated.exists() or not translated.is_file():
        return JobResult(False, f"Arquivo traduzido inválido: {translated}")

    if normalized == "godot":
        try:
            plan = godot_core.read_plan(project, workspace)
            lines = godot_core.read_translation_file(plan, translated)
            godot_core.validate_translation(plan, lines)
            return JobResult(True, "TXT Godot validado.")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return JobResult(False, str(exc))

    warnings: list[str] = []

    if normalized == ENGINE_RENPY:
        placeholders = workspace / RENPY_PLACEHOLDERS
        map_file = workspace / RENPY_MAP
        if not placeholders.exists():
            return JobResult(False, f"Arquivo obrigatório ausente: {placeholders}")
        if not map_file.exists():
            return JobResult(False, f"Arquivo obrigatório ausente: {map_file}")

        t_map = renpy_load_translations(translated)
        p_map = renpy_load_placeholders(placeholders)
        plan_sources = renpy_new_sources_from_plan(workspace)
        plan_counts = {key: len(rows) for key, rows in plan_sources.items()} if plan_sources is not None else None
        if not t_map and not (plan_counts is not None and sum(plan_counts.values()) == 0):
            return JobResult(False, "TXT traduzido não possui blocos válidos (Ren'Py).")

        keys_to_validate = sorted(plan_counts.keys()) if plan_counts is not None else sorted(t_map.keys())
        for chave in keys_to_validate:
            tr_list = t_map.get(chave, [])
            ph_list = p_map.get(chave)
            if ph_list is None:
                warnings.append(f"Chave {chave} sem placeholders correspondentes.")
                continue
            expected_count = plan_counts[chave] if plan_counts is not None else len(ph_list)
            actual_count = len(tr_list)
            if plan_sources is not None:
                actual_count += len(renpy_legacy_spacing_tail(plan_sources[chave], actual_count))
            if actual_count != expected_count:
                warnings.append(
                    f"Chave {chave}: {len(tr_list)} traduções vs {expected_count} esperada(s) pelo plano."
                )
            # Each Ren'Py placeholder block may end with an empty separator.
            placeholder_count = len(ph_list)
            if placeholder_count == expected_count + 1 and not ph_list[-1]:
                placeholder_count -= 1
            if placeholder_count != expected_count:
                warnings.append(
                    f"Chave {chave}: {placeholder_count} placeholders vs {expected_count} esperado(s) pelo plano."
                )

    elif normalized == ENGINE_RPGM:
        placeholders = workspace / RPGM_PLACEHOLDERS
        map_file = workspace / RPGM_MAP
        if not placeholders.exists():
            return JobResult(False, f"Arquivo obrigatório ausente: {placeholders}")
        if not map_file.exists():
            return JobResult(False, f"Arquivo obrigatório ausente: {map_file}")

        t_map = rpgm_load_translations(translated)
        p_map = rpgm_load_placeholders(placeholders)
        if not t_map and not (rpgm_export_uses_only_memory(workspace) and not translated.read_text(encoding="utf-8-sig").strip()):
            return JobResult(False, "TXT traduzido não possui blocos válidos (RPGM).")

        for chave, tr_list in t_map.items():
            ph_list = p_map.get(chave)
            if ph_list is None:
                warnings.append(f"Chave {chave} sem placeholders correspondentes.")
                continue
            if len(tr_list) != len(ph_list):
                warnings.append(
                    f"Chave {chave}: {len(tr_list)} traduções vs {len(ph_list)} placeholders."
                )
    elif normalized == ENGINE_UNITY:
        placeholders = workspace / UNITY_PLACEHOLDERS
        map_file = workspace / UNITY_MAP
        if not placeholders.exists():
            return JobResult(False, f"Arquivo obrigatório ausente: {placeholders}")
        if not map_file.exists():
            return JobResult(False, f"Arquivo obrigatório ausente: {map_file}")

        t_map = unity_load_translations(translated)
        p_map = unity_load_placeholders(placeholders)
        if not t_map:
            return JobResult(False, "TXT traduzido não possui blocos válidos (Unity).")

        for chave, tr_list in t_map.items():
            ph_list = p_map.get(chave)
            if ph_list is None:
                warnings.append(f"Chave {chave} sem placeholders correspondentes.")
                continue
            if len(tr_list) != len(ph_list):
                warnings.append(
                    f"Chave {chave}: {len(tr_list)} traduções vs {len(ph_list)} placeholders."
                )
    else:
        return JobResult(False, f"Engine não suportada: {engine}")

    message = "Pré-validação concluída."
    if warnings:
        message = "Pré-validação concluída com alertas."
    return JobResult(True, message, warnings=warnings)


def importar(
    engine: str,
    project_dir: str | Path,
    workspace_dir: str | Path,
    translated_txt_path: str | Path,
    criar_backup: bool,
    *,
    renpy_language: str = "portuguese",
    rpgm_install_overlay: bool = False,
) -> JobResult:
    normalized = normalize_engine(engine)
    workspace = engine_workspace_dir(normalized, workspace_dir)

    pre = pre_validar_importacao(normalized, project_dir, workspace_dir, translated_txt_path, renpy_language=renpy_language)
    if not pre.success:
        return pre

    if normalized == ENGINE_RENPY:
        result = importar_renpy(
            project_dir,
            workspace,
            translated_txt_path=translated_txt_path,
            criar_backup=criar_backup,
        )
    elif normalized == ENGINE_RPGM:
        result = importar_rpgm(
            project_dir,
            workspace,
            translated_txt_path=translated_txt_path,
            criar_backup=criar_backup,
            install_overlay=rpgm_install_overlay,
        )
    elif normalized == ENGINE_UNITY:
        result = importar_unity(
            project_dir,
            workspace,
            translated_txt_path=translated_txt_path,
            criar_backup=criar_backup,
        )
    elif normalized == "godot":
        result = godot_core.importar_godot(Path(project_dir), workspace, Path(translated_txt_path))
    else:
        return JobResult(False, f"Engine não suportada: {engine}")

    all_warnings = pre.warnings + result.warnings
    result.warnings = all_warnings
    return result


def translation_filename_for_engine(engine: str) -> str:
    normalized = normalize_engine(engine)
    if normalized == ENGINE_RENPY:
        return RENPY_TRANSLATIONS
    if normalized == ENGINE_RPGM:
        return RPGM_TRANSLATIONS
    if normalized == ENGINE_UNITY:
        return UNITY_TRANSLATIONS
    if normalized == "godot":
        return godot_core.TRANSLATIONS_FILENAME
    raise ValueError(f"Engine não suportada: {engine}")
