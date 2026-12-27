(function () {
  // Evita salvar duas vezes quando se toca duas vezes no botão
  document.addEventListener('submit', function (evento) {
    var form = evento.target;
    if (form.getAttribute('data-enviando')) { evento.preventDefault(); return; }
    form.setAttribute('data-enviando', '1');
  });
  window.addEventListener('pageshow', function () {
    var forms = document.querySelectorAll('form[data-enviando]');
    for (var i = 0; i < forms.length; i++) { forms[i].removeAttribute('data-enviando'); }
  });

  // Filtra a lista enquanto se digita, sem ligar para acentos
  function simplificar(texto) {
    return texto.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  }

  function filtrar(campo) {
    var seletor = campo.getAttribute('data-filtrar');
    var busca = simplificar(campo.value.trim());
    var termos = busca.split(/\s+/);
    var junto = busca.replace(/[\s\-_]+/g, '');   // "zt-230" acha "ZT230"
    var itens = document.querySelectorAll(seletor + ' .item');
    var visiveis = 0;
    for (var i = 0; i < itens.length; i++) {
      var texto = simplificar(itens[i].getAttribute('data-texto') || itens[i].textContent);
      var achou = termos.every(function (t) { return texto.indexOf(t) !== -1; }) ||
        (junto !== '' && texto.indexOf(junto) !== -1);
      itens[i].hidden = !achou;
      if (achou) { visiveis++; }
    }
    var aviso = document.querySelector('[data-sem-resultado="' + seletor + '"]');
    if (aviso) { aviso.hidden = visiveis > 0 || busca === ''; }
  }

  var campos = document.querySelectorAll('[data-filtrar]');
  for (var i = 0; i < campos.length; i++) {
    campos[i].addEventListener('input', function (evento) { filtrar(evento.target); });
    if (campos[i].value) { filtrar(campos[i]); }
  }

  // Abre o que o endereço indica (#p12 = problema 12)
  function abrirPeloEndereco() {
    var alvo = location.hash && document.getElementById(location.hash.slice(1));
    if (alvo && alvo.tagName === 'DETAILS') { alvo.open = true; }
  }
  abrirPeloEndereco();
  window.addEventListener('hashchange', abrirPeloEndereco);
})();
