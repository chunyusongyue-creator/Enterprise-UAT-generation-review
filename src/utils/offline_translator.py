"""Argos translation helpers. UI display stays separate from Excel report exports.

UI translation never mutates scoring input. Excel translation is output-only,
and checks both en->zh and zh->en language packs when requested.
"""
from __future__ import annotations

from functools import lru_cache
import re
import threading

_CJK = re.compile(r"[\u3400-\u9fff]")
_ID = re.compile(r"\b(?:REQ-\d+|AI-TC-\d+|T\d+(?:\.\d+)?|F\d+)\b", re.I)
# Literal system states and code spans must survive translation byte-for-byte:
# a neural translator otherwise turns SUCCESSFUL into "SUCCESFUL" and changes
# the business meaning of an expected result.
_LOCK = threading.Lock()
_CHECKED = False
_TRANSLATOR = None


def ensure_language_pack() -> bool:
    """Check and optionally install zh->en package once per Python process.

    If installation fails or the optional dependency is missing, return False.
    This never alters input data or prevents the application from running.
    """
    global _CHECKED, _TRANSLATOR
    if _CHECKED:
        return _TRANSLATOR is not None
    with _LOCK:
        if _CHECKED:
            return _TRANSLATOR is not None
        _CHECKED = True
        try:
            from argostranslate import package, translate

            def get_pair():
                langs = translate.get_installed_languages()
                zh = next((lang for lang in langs if lang.code == "zh"), None)
                en = next((lang for lang in langs if lang.code == "en"), None)
                return zh.get_translation(en) if zh is not None and en is not None else None

            _TRANSLATOR = get_pair()
            if _TRANSLATOR is None:
                package.update_package_index()
                candidate = next((p for p in package.get_available_packages()
                                  if p.from_code == "zh" and p.to_code == "en"), None)
                if candidate is not None:
                    package.install_from_path(candidate.download())
                    _TRANSLATOR = get_pair()
        except Exception:
            _TRANSLATOR = None
        return _TRANSLATOR is not None


@lru_cache(maxsize=2048)
def translate_zh_to_en_display(text: str) -> str:
    """Return a translated string, never mutate input; fail open to raw text."""
    if not isinstance(text, str) or not _CJK.search(text):
        return text
    if not ensure_language_pack():
        return text
    try:
        protected = {}

        def protect(match):
            key = f"ZXQMARKER{len(protected)}ZXQ"
            protected[key] = match.group(0)
            return key

        translated = _TRANSLATOR.translate(_ID.sub(protect, text))
        if not isinstance(translated, str) or not translated.strip():
            return text
        for key, original in protected.items():
            translated = re.sub(re.escape(key), lambda _: original, translated, flags=re.I)
        return translated if not _CJK.search(translated) else text
    except Exception:
        return text


def ui_display_only(value, language="中文"):
    """Presentation-only adapter; do not apply to editable controls or file content."""
    if language != "English" or not isinstance(value, str):
        return value
    return translate_zh_to_en_display(value)

# --- Excel-only bilingual Argos translation; old UI translation is untouched. ---
_EXPORT_LOCK = threading.Lock()


def ensure_export_language_pack(source_code: str, target_code: str):
    """Return installed Argos translator; install ONLY the missing direction.

    The model package is distinct from the ``argostranslate`` pip dependency.
    First-time download needs network; once installed all reports work offline.
    Errors are deliberately raised so Excel reports cannot silently be half-
    translated or hide the actual reason for a failed export.
    """
    src = str(source_code).strip().lower()
    dst = str(target_code).strip().lower()
    if (src, dst) not in (("en", "zh"), ("zh", "en")):
        raise ValueError(f"不支持的翻译方向：{src}→{dst}")
    try:
        from argostranslate import package, translate
    except ImportError as exc:
        raise RuntimeError(
            "未安装 argostranslate Python 依赖。请在项目的虚拟环境执行："
            "python -m pip install -r requirements.txt"
        ) from exc

    def find_translator():
        languages = {language.code: language for language in translate.get_installed_languages()}
        source = languages.get(src)
        target = languages.get(dst)
        if source is not None and target is not None:
            try:
                return source.get_translation(target)
            except (ValueError, LookupError, RuntimeError):
                return None
        return None

    with _EXPORT_LOCK:
        try:
            found = find_translator()
            if found is not None:
                return found
        except Exception as exc:
            raise RuntimeError(f"读取 Argos 已安装语言包失败（{src}→{dst}）：{exc}") from exc

        try:
            package.update_package_index()
            candidates = [p for p in package.get_available_packages()
                          if p.from_code == src and p.to_code == dst]
            if not candidates:
                raise RuntimeError(f"语言包索引中没有 {src}→{dst} 模型")
            package.install_from_path(candidates[0].download())
            found = find_translator()
            if found is None:
                raise RuntimeError("模型安装完成后仍无法取得翻译器")
            return found
        except Exception as exc:
            raise RuntimeError(
                f"Argos {src}→{dst} 离线语言包未就绪；首次下载需联网。"
                f"具体原因：{type(exc).__name__}: {exc}。"
                "请在项目虚拟环境执行 python 检查双向语言包.py 后重试。"
            ) from exc



def _prepare_installed_stanza_for_offline_export(translator) -> None:
    """Disable Stanza's *automatic update request* for packaged Argos models.

    Some Argos language packages use Stanza for sentence splitting. Stanza's
    default Pipeline() tries fetching resources.json from GitHub, even if the
    matching Argos model has already been installed locally. Attach a local-only
    loader to this translation object's sentencizer, not to global Stanza or
    any installed third-party source code.

    Only actual cached model files may be used. Missing files raise a clear
    error rather than triggering network access or outputting fake translations.
    """
    from types import MethodType

    try:
        from argostranslate import sbd, settings
    except ImportError:
        return  # Let the ordinary translation code report missing dependency.

    stanza_class = getattr(sbd, "StanzaSentencizer", None)
    if stanza_class is None:
        return

    seen = set()

    def visit(node):
        if node is None or id(node) in seen:
            return
        seen.add(id(node))
        sentencizer = getattr(node, "sentencizer", None)
        if isinstance(sentencizer, stanza_class) and not getattr(
            sentencizer, "_uat_offline_pipeline_enabled", False
        ):
            def local_only_pipeline(instance):
                if instance.stanza_pipeline is None:
                    packaged = getattr(instance.pkg, "packaged_sbd_path", None)
                    model_dir = (packaged if packaged is not None
                                 and "stanza" in str(packaged).lower()
                                 else instance.pkg.package_path / "stanza")
                    try:
                        instance.stanza_pipeline = sbd.stanza.Pipeline(
                            lang=instance.stanza_lang_code,
                            dir=str(model_dir),
                            processors="tokenize",
                            use_gpu=(settings.device == "cuda"),
                            logging_level="WARNING",
                            download_method=None,  # Official Stanza offline mode.
                        )
                    except (OSError, ValueError, RuntimeError) as exc:
                        raise RuntimeError(
                            "本地 Stanza 分句资源不完整或不可用；已禁用联网更新。"
                            "请检查已安装的 Argos 语言包是否包含其 stanza/ 资源。"
                            f" 原因：{type(exc).__name__}: {exc}"
                        ) from exc
                return instance.stanza_pipeline

            sentencizer.lazy_pipeline = MethodType(local_only_pipeline, sentencizer)
            sentencizer._uat_offline_pipeline_enabled = True

        # Argos can wrap a PackageTranslation in CachedTranslation or
        # CompositeTranslation. Traverse only known translation wrappers.
        for nested_field in ("underlying", "t1", "t2"):
            visit(getattr(node, nested_field, None))

    visit(translator)

# The Excel exporter temporarily masks requirement IDs and literal status values
# as EVALTOKEN0000, EVALTOKEN0001, ... . Never feed these private markers to a
# neural translator: tokenization may split or change them, and restoration fails.
_EXPORT_PLACEHOLDER = re.compile(r"(EVALTOKEN\d{4,})", re.IGNORECASE)


def _translate_report_preserving_markers(text: str, translator) -> str:
    """Translate only prose spans; copy each exporter marker byte-for-byte.

    This helper is intentionally limited to Excel report presentation. The
    original UAT Case and scorer JSON are never changed. It is independently
    testable with a fake translator and does not need network access.
    """
    parts = _EXPORT_PLACEHOLDER.split(text)
    rendered = []
    for part in parts:
        if not part:
            continue
        if _EXPORT_PLACEHOLDER.fullmatch(part):
            rendered.append(part)
            continue
        # Preserve spaces/newlines adjacent to opaque markers, which often
        # delimit business IDs or literal system-status strings.
        if not part.strip():
            rendered.append(part)
            continue
        match = re.fullmatch(r"(\s*)(.*?)(\s*)", part, flags=re.DOTALL)
        assert match is not None
        leading, prose, trailing = match.groups()
        if not prose:
            rendered.append(part)
            continue
        translated = translator.translate(prose)
        if not isinstance(translated, str) or not translated.strip():
            raise RuntimeError("离线翻译返回了空片段，已停止生成 Excel。")
        if re.search(r"EVAL\s*TOKEN\s*\d+", translated, re.IGNORECASE):
            raise RuntimeError("离线翻译产生了异常占位符，已停止生成 Excel。")
        rendered.append(leading + translated + trailing)
    result = "".join(rendered)
    expected = _EXPORT_PLACEHOLDER.findall(text)
    actual = _EXPORT_PLACEHOLDER.findall(result)
    if actual != expected:
        raise RuntimeError("离线翻译未能完整保留内部占位符，已停止生成 Excel。")
    return result


def translate_report_text(text: str, source_code: str, target_code: str) -> str:
    """Translate Excel text, keeping all pre-masked identifiers unchanged."""
    if not isinstance(text, str) or not text.strip():
        return text
    translator = ensure_export_language_pack(source_code, target_code)
    _prepare_installed_stanza_for_offline_export(translator)
    try:
        result = _translate_report_preserving_markers(text, translator)
    except Exception as exc:
        raise RuntimeError(
            f"Argos {source_code}→{target_code} 翻译时失败：{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(result, str) or not result.strip():
        raise RuntimeError(f"Argos {source_code}→{target_code} 返回空译文")
    if str(target_code).strip().lower() == "zh":
        # Small, meaning-preserving banking terminology fix: Argos sometimes
        # produces the unnatural literal "钱包已经借记" for a wallet debit.
        # Do not change the original Case or the English report.
        result = re.sub(r"钱包(?:已经|已)(?:被)?借记", "钱包已被扣款", result)
    return result
