"""Navigation to real modules, with explicit locations and incomplete integrations."""
from __future__ import annotations

from pathlib import Path
from typing import Any

IDENTIFY = "🔎 Identificar Obra"
NOVEL = "📖 Novel e livros"
MODULES = "🧭 Módulos"
GSI = "🤖 Central GSI"
ARCHIVE = "📦 Arquivamento"
CHAT = "💬 Chat com IA"
JOBS = "📋 Jobs e pendências"
NAVIGATION_MODES = (IDENTIFY, NOVEL, MODULES, GSI, ARCHIVE, CHAT, JOBS)

PROJECT_VIEWS = ("Central inteligente", "Modo técnico")
PANEL_TARGETS = {
    "history": "Projetos salvos — Histórico",
    "voice_bank": "Banco de vozes autorizadas",
    "worker": "Máquina auxiliar NF-WORKER01",
    "services": "Controle individual dos serviços",
    "media_turbo": "Media Turbo",
    "research": "Pesquisa avançada",
    "youtube_settings": "Configuração avançada do YouTube",
    "business": "Negócio e monetização",
    "reviews": "Revisões e pendências",
}

MODULE_INVENTORY = (
    ("Identificação e pesquisa", "Disponível", "Identificar Obra", "URL, transcrição, OCR, fontes e evidências."),
    ("Novel e livros", "Fluxo integrado", "Novel e livros", "Importar, ler, validar, traduzir com clique explícito, gerar/retomar audiobook autorizado e exportar edições."),
    ("Projetos salvos", "Painel existente", "Identificar Obra → Histórico", "Reabrir análise sem repetir a pesquisa."),
    ("Central GSI", "Disponível", "Central GSI", "Handoff de canais e revisão de reivindicações; não é um gerador de novels."),
    ("Chat com IA", "Disponível", "Chat com IA", "Interface de conversa e ações já suportadas."),
    ("Jobs e pendências", "Consulta disponível", "Jobs e pendências", "Consultar estados e pausas da fila, com filtros e navegação por páginas."),
    ("Tradução e legendas", "Depende de projeto", "Identificar Obra → Tradução, legendas e dublagem", "Controles reais aparecem ao abrir um projeto."),
    ("Qualidade e revisão de legendas", "Painéis existentes", "Projeto aberto → qualidade; revisão rápida de legendas", "Validação e revisão continuam pelos gates existentes."),
    ("Dublagem e montagem", "Depende de projeto", "Projeto aberto → dublagem", "Exige tradução aceita e configuração de voz."),
    ("Produção multilíngue", "Depende de projeto", "Projeto aberto → ciclo completo", "Etapas PT, EN e ZH com estado separado."),
    ("YouTube", "Depende de projeto", "Projeto aberto → Publicação YouTube", "Mantém pré-requisitos, aprovação e controles atuais."),
    ("Neural Cast e voz expressiva", "Controles existentes", "Barra lateral → Neural Cast / Sintetizador", "Configurações de elenco e expressão."),
    ("Banco de vozes", "Recolhido", "Barra lateral → Banco de vozes autorizadas", "Importação e seleção de vozes autorizadas."),
    ("NovelVoice Lab", "Depende de projeto", "Projeto aberto → NovelVoice Lab", "Corpus, diagnóstico e plano; a existência do painel não comprova treinamento."),
    ("Estudo, Gold e comparação", "Painéis existentes", "Barra lateral → estudos e revisões", "Revisões e estados atuais continuam em seus painéis."),
    ("Worker e serviços", "Recolhido", "Barra lateral → NF-WORKER01 / Controle individual", "Disponibilidade e execução são informações distintas."),
    ("Pesquisa avançada", "Recolhido", "Barra lateral → Pesquisa avançada", "Configurações dos provedores e recursos de pesquisa."),
    ("Media Turbo", "Recolhido", "Barra lateral → Media Turbo", "Painel de configuração; a aplicação efetiva depende do pipeline."),
    ("Saúde e diagnóstico", "Recolhido", "Início da tela → central de saúde / diagnóstico", "Estado real e histórico de erros."),
    ("Limpeza e restauração", "Recolhido", "Início da tela → Limpeza segura", "Prévia e quarentena existentes; navegar não executa limpeza."),
    ("Arquivamento", "Prévia disponível", "Arquivamento", "Simulação existente; não transfere nem apaga arquivos ao abrir."),
    ("Núcleo Soberano", "Controles existentes", "Barra lateral → Núcleo Soberano", "Preferências e limites da instalação."),
    ("Monetização", "Painel existente", "Barra lateral → Negócio e monetização", "Planejamento e registros; não comprova publicação ou receita."),
    ("Estúdio criativo +18", "Integração parcial", "Identificar Obra → Estúdio criativo +18, quando habilitado", "O painel atual mostra pendências; autoria/monetização completas não foram portadas."),
    ("Autoria de novels", "Estúdio persistente; pesquisa externa manual", "Módulos → Novel e livros → Estúdio de criação de novel", "Planejamento e capítulos com candidatos de IA revisáveis, histórico de versões e integração pela validação de direitos."),
    ("Tradução e audiobook de livros", "Painel integrado; execução explícita", "Novel e livros → Tradução e acompanhamento / Audiobook", "Usa serviços Books com tradução explícita, validação atual, licença e voz autorizada; não inicia sozinho ao abrir."),
    ("Catálogo canônico", "Backend sem tela completa", "novelfinder/catalog", "Biblioteca de identidade/aliases existe; a tela de catálogo completo não está ligada."),
    ("Central inteligente do projeto", "Depende de projeto", "Módulos → Projeto aberto → Central inteligente", "Resumo existente de tradução, dublagem, YouTube, revisões e memória; não inicia uma nova produção."),
    ("Songe", "API verificada em 01/12/2026", "Serviço local em 127.0.0.1:7613/v1; integração por cliente", "Em 01/12/2026 às 17:35 UTC, /v1/models respondeu com songe/qwen3.5-2b. Essa observação não verifica o estado atual nem inicia uma inferência."),
    ("PiBot", "Preparado; transporte real pendente", "Pacote de integração PiBot / ponte MCP NovelFinder", "Adaptador de leitura preparado. Validação completa do cliente e ativação aguardam a janela autorizada."),
    ("OpenBot", "Preparado; instalação e backend pendentes", "Pacote de integração OpenBot", "Perfil Songe e contrato MCP preparados. Instalação, Intelligence/licença e conversa real ainda precisam de aceite."),
    ("OpenSet27B", "Instalado; uso sob demanda em validação", "Pacote OpenSet-LLM e launcher sob demanda em preparo", "Peso e motor 0.3.5 instalados; benchmark anterior executou em CPU, mas a reserva de RAM foi reprovada. Abrir este catálogo não carrega o modelo."),
)


def clear_legacy_overlay(session_state: Any) -> None:
    session_state["gsi_idle_open"] = False
    session_state["nf_project_archive_open"] = False
    session_state.pop("nf_module_panel", None)


def select_mode(session_state: Any, mode: str) -> None:
    if mode not in NAVIGATION_MODES:
        raise ValueError("Modo desconhecido.")
    session_state["nf_nav_mode"] = mode
    clear_legacy_overlay(session_state)


def select_existing_panel(session_state: Any, panel: str) -> None:
    """Navigate to the existing identification screen; never call a panel action."""
    if panel not in PANEL_TARGETS:
        raise ValueError("Painel desconhecido.")
    select_mode(session_state, IDENTIFY)
    session_state["nf_module_panel"] = panel


def panel_expanded(session_state: Any, panel: str, default: bool = False) -> bool:
    """Keep existing automatic visibility and honour an explicit navigation click."""
    return bool(default or session_state.get("nf_module_panel") == panel)


def select_project_view(session_state: Any, view: str) -> bool:
    """Preserve project/coordinator objects; a stale click cannot open a missing project."""
    if view not in PROJECT_VIEWS:
        raise ValueError("Visão de projeto desconhecida.")
    if not session_state.get("last_artifacts"):
        return False
    select_mode(session_state, IDENTIFY)
    session_state["interface_mode"] = view
    return True


def render_module_hub(st: Any) -> None:
    st.header("🧭 Módulos do NovelFinder")
    st.caption("Acesso às telas disponíveis e localização dos controles que dependem de um projeto ou ficam recolhidos.")
    cols = st.columns(3)
    for index, (label, mode) in enumerate((
        ("Abrir Novel e livros", NOVEL), ("Abrir Central GSI", GSI), ("Abrir Chat com IA", CHAT),
        ("Abrir identificação e histórico", IDENTIFY), ("Abrir prévia de arquivamento", ARCHIVE),
        ("Abrir Jobs e pendências", JOBS),
    )):
        cols[index % 3].button(label, key="nf_modules_open_" + str(index),
                               on_click=select_mode, args=(st.session_state, mode), width="stretch")
    st.subheader("Painéis existentes")
    panel_labels = {label: key for key, label in PANEL_TARGETS.items()}
    selected_panel = st.selectbox("Painel", list(panel_labels), key="nf_modules_panel_choice")
    st.button("Abrir painel na tela de identificação", key="nf_modules_open_panel",
              on_click=select_existing_panel,
              args=(st.session_state, panel_labels[selected_panel]), width="stretch")
    st.caption("O painel selecionado será expandido na sua localização atual. As ações continuam nos controles do próprio painel.")
    st.subheader("Projeto aberto")
    has_project = bool(st.session_state.get("last_artifacts"))
    project_cols = st.columns(2)
    project_cols[0].button("Abrir Central inteligente", key="nf_modules_project_summary",
                           disabled=not has_project, on_click=select_project_view,
                           args=(st.session_state, "Central inteligente"), width="stretch")
    project_cols[1].button("Abrir controles técnicos do projeto", key="nf_modules_project_technical",
                           disabled=not has_project, on_click=select_project_view,
                           args=(st.session_state, "Modo técnico"), width="stretch")
    if not has_project:
        st.caption("Abra um projeto pelo Histórico para acessar essas duas visões.")
    query = st.text_input("Encontrar módulo", key="nf_modules_filter").strip().casefold()
    rows = [{"Módulo": name, "Estado da interface": state, "Onde abrir": where, "Função atual": detail}
            for name, state, where, detail in MODULE_INVENTORY
            if not query or query in " ".join((name, state, where, detail)).casefold()]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.caption("Os painéis de projeto continuam na tela de identificação, preservando o coordenador do ciclo. Entradas sem integração completa são descritas, sem ações fictícias.")


def render_selected_module(st: Any, *, project_root: Path | str, data_dir: Path | str,
                           coordinator_active: bool = False) -> bool:
    """Return handled; only the app may stop, after its canonical cycle decision."""
    mode = st.session_state.get("nf_nav_mode")
    if mode not in {NOVEL, MODULES, GSI, ARCHIVE, CHAT, JOBS}:
        return False
    if coordinator_active:
        st.info("O ciclo do projeto continua ativo. Seus controles técnicos permanecem abaixo desta tela.")
    if mode == NOVEL:
        from .novel_workspace import render_novel_workspace
        render_novel_workspace(st, data_dir=data_dir)
    elif mode == MODULES:
        render_module_hub(st)
    elif mode == GSI:
        from .gsi_control_center import render_gsi_control_center
        render_gsi_control_center(st)
    elif mode == JOBS:
        from .jobs_admin_panel import render_jobs_admin_panel
        render_jobs_admin_panel(st, project_root=project_root)
    elif mode == ARCHIVE:
        from .project_archive_panel import render_project_archive_panel
        render_project_archive_panel(st, project_root=project_root,
                                     analyses_root=Path(data_dir) / "analyses",
                                     catalog_path=Path(data_dir) / "archive_catalog_v1.json")
    else:
        from .chat_interface import render_chat
        render_chat()
    return True
