let listLifetime
function listPage(label,main=$('#page')){
 listLifetime=new AbortController()
 main.innerHTML='<section class="ledger"><div class="lookup"><input type="search" autocomplete="off" placeholder="'+label+'" aria-label="'+label+'"><span class="note" role="status"></span></div><div class="results"></div></section>'
 return {query:main.querySelector('input'),results:main.querySelector('.results'),note:main.querySelector('.note')}
}
