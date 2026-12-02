# UI.01 — fundação visual (em revisão)

A interface mantém os fragmentos de controles existentes e os organiza em uma estrutura compartilhada em `src/volleycuts/web/layout.py`. A navegação por fragmentos é feita por `static/ui.js`; estilos e ícone são locais. O cabeçalho consulta as APIs existentes e informa falhas de consulta. Fotos de perfil remotas não são carregadas automaticamente. Nenhum contrato ou fluxo de autenticação foi alterado.

Os cinco arquivos originais de `Desing/` são idênticos aos publicados no commit `e5baaae`; o ícone usado pela interface é uma cópia. O aplicativo Pencil não estava disponível neste ambiente, portanto as páginas e referências internas de `VolleyCuts.pen` não puderam ser inspecionadas ou homologadas. A paleta segue a especificação textual; fontes de sistema substituem Inter quando indisponível e os ícones de navegação usam símbolos locais. A correspondência visual com o PEN permanece pendente de revisão humana.

Para a regressão completa no Windows, defina `VOLLEYCUTS_TEST_FFMPEG_DIR` para a pasta com `ffmpeg.exe` e `ffprobe.exe`, e `VOLLEYCUTS_TESSDATA_DIR` para a pasta do modelo OCR, antes de rodar `python -m pytest`. A validação deve usar dados vazios ou sintéticos, sem conta Twitch.
