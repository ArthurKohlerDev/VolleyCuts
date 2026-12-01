"""Read-only diagnostics while the capture service is under construction."""

CAPTURE_UI = """<hr><h2>Captura local</h2>
<p>Captura e geração de cortes locais ainda estão em desenvolvimento.</p>
<p id="capture-dependencies">Verificando ferramentas...</p>
<script>
async function captureDependencies(){const target=document.getElementById('capture-dependencies');
try{const response=await fetch('/api/v1/capture/dependencies');if(!response.ok)throw Error();const data=await response.json();
target.textContent=['streamlink','ffmpeg','ffprobe'].map(name=>name+': '+(data.dependencies[name].available?data.dependencies[name].version:'não encontrado')).join(' | ');
}catch{target.textContent='Diagnóstico indisponível.';}}
captureDependencies();
</script></html>"""
