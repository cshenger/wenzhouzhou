from __future__ import annotations

from app.config import PROJECT_ROOT, Settings, load_settings


def test_settings_repr_hides_api_key():
    s = Settings(siliconflow_api_key="sk-very-secret")
    assert "sk-very-secret" not in repr(s)
    assert "sk-very-secret" not in str(s)
    masked = s.masked_dict()
    assert "sk-very-secret" not in str(masked)
    assert masked["siliconflow_api_key"] == "***已配置***"


def test_masked_dict_when_key_missing():
    assert Settings(siliconflow_api_key="").masked_dict()["siliconflow_api_key"] == "***未配置***"


def test_precedence_defaults_yaml_env_file_process_env(tmp_path, monkeypatch):
    yaml_path = tmp_path / "config.yaml"
    yaml_path.write_text("top_k: 3\nmax_candidates: 4\nollama_model: from-yaml\n", encoding="utf-8")
    env_path = tmp_path / ".env"
    env_path.write_text(
        "TOP_K=5\nMAX_CANDIDATES=6\nOLLAMA_MODEL=from-dotenv\nOLLAMA_THINK_REWRITE=true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TOP_K", "7")

    s = load_settings(env_file=env_path, config_file=yaml_path)
    assert s.top_k == 7  # 进程环境变量优先级最高
    assert s.max_candidates == 6  # .env 覆盖 yaml
    assert s.ollama_model == "from-dotenv"  # .env 覆盖 yaml
    assert s.ollama_think_rewrite is True  # 字符串布尔被正确解析
    assert s.chroma_collection == "idiom_rewrite"  # 默认值


def test_unknown_env_keys_ignored(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("NOT_A_REAL_KEY=123\nTOP_K=4\n", encoding="utf-8")
    s = load_settings(env_file=env_path, config_file=tmp_path / "missing.yaml")
    assert s.top_k == 4


def test_relative_paths_resolve_to_project_root():
    s = Settings()
    assert s.chroma_dir_abs.is_absolute()
    assert s.chroma_dir_abs.name == "chroma_db"
    assert s.idiom_path_abs.name == "idiom_merged.json"


def test_chain_data_path_is_self_contained():
    s = Settings()
    assert s.idiom_chain_path_abs.is_relative_to(PROJECT_ROOT)
    assert s.idiom_chain_path_abs.is_file()


def test_default_embed_provider_is_local_ollama():
    s = Settings(ollama_base_url="http://localhost:11434")
    assert s.embed_provider == "ollama"
    assert s.effective_embed_model == "quentinz/bge-large-zh-v1.5"
    assert s.effective_embed_url == "http://localhost:11434/api/embed"
    assert s.embedding_configured() is True


def test_embed_provider_switch_to_siliconflow():
    s = Settings(embed_provider="siliconflow", siliconflow_api_key="sk-x")
    assert s.effective_embed_model == "BAAI/bge-large-zh-v1.5"
    assert s.effective_embed_url == "https://api.siliconflow.cn/v1/embeddings"
    assert s.embedding_configured() is True
    assert Settings(embed_provider="siliconflow", siliconflow_api_key="").embedding_configured() is False
