from artwork import read_art, export_art
import argparse
import html
import json
import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape as xml

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
PUBLIC = Path('public')
OUT = Path('dist')
BASE = os.getenv('SITE_BASE', '').strip('/')
BASE = '/' + BASE + '/' if BASE else '/'
SITE = os.getenv('SITE_URL', '').rstrip('/')
e = lambda x: html.escape(str(x), quote=True)
url = lambda path='': BASE + quote(path.lstrip('/'), safe='/')
slug_pattern = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
errors = []
groups = {}
content_paths = {}
cfg = json.loads(Path('src/config.json').read_text())
statuses = ('Ilustración', 'Lore parcial', 'Entrada completa')

def asset(path):
    return (isinstance(path, str) and bool(path) and not Path(path).is_absolute()
            and (PUBLIC / path).resolve().is_relative_to(PUBLIC.resolve())
            and (PUBLIC / path).is_file())

def external(value):
    return isinstance(value, str) and urlsplit(value).scheme == 'https' and bool(urlsplit(value).netloc)

def normalize_entry(group, path, data):
    if group in ('obras', 'criaturas'):
        data.setdefault('slug', path.stem)
        if not data['slug']:
            data['slug'] = path.stem
        if data.get('draft') or data.get('published') is False:
            data['estado_publicacion'] = 'borrador'
    if group == 'obras' and 'title' in data:
        aliases = {'title':'titulo','image':'imagen','collection':'coleccion','category':'categoria',
                   'year':'ano','description':'descripcion','date':'fecha','featured':'destacada',
                   'order':'orden','character':'personaje','campaign':'campana','technique':'tecnica',
                   'format':'formato','tags':'etiquetas','caption':'descripcion_ampliada',
                   'credits':'creditos','inktoberPrompt':'prompt','contentWarning':'aviso'}
        for source, target in aliases.items():
            if source in data:
                data[target] = data.pop(source)
        if 'ano' in data:
            data['ano'] = str(data['ano'])
        if 'categoria' in data:
            data['categoria'] = cfg['categorias_cms'].get(data['categoria'],data['categoria'])
        related = data.pop('externalLink','')
        if related:
            data['enlaces'] = [{'titulo':'Enlace relacionado','url':related}]
    if group == 'obras':
        long_description = data.get('longDescription') or data.get('detailText') or data.get('descripcion', '')
        data['longDescription'] = long_description
        data['shortDescription'] = data.get('shortDescription') or long_description
        data['descripcion'] = long_description
    if isinstance(data.get('imagen'),str):
        data['imagen'] = data['imagen'].removeprefix('/byjahr/').removeprefix('/')
    return data

def validate_dnd_stats(stats):
    if not isinstance(stats, dict):
        raise ValueError('estadisticas_dnd debe ser un objeto')
    def text(value):
        return isinstance(value, str) and bool(value.strip())
    for key in ('clasificacion', 'credito', 'como_dirigirlo'):
        if not text(stats.get(key)):
            raise ValueError(f'estadisticas_dnd: falta {key}')
    for key in ('datos', 'rasgos', 'acciones', 'acciones_adicionales', 'reacciones'):
        rows = stats.get(key, [])
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != 2 or not all(map(text, row)) for row in rows
        ):
            raise ValueError(f'estadisticas_dnd: pares de texto inválidos en {key}')
    rows = stats.get('atributos')
    if not isinstance(rows, list) or len(rows) != 6 or any(
        not isinstance(row, list) or len(row) != 4 or type(row[1]) is not int
        or not all(text(row[i]) for i in (0, 2, 3)) for row in rows
    ):
        raise ValueError('estadisticas_dnd: se requieren seis filas de atributos')


def validate_bestiary_editorial(data):
    def nonempty(value):
        return isinstance(value, str) and bool(value.strip())

    if not isinstance(data, dict):
        raise ValueError('editorial debe ser un objeto')
    for field in ('registro', 'apertura'):
        if not nonempty(data.get(field)):
            raise ValueError(f'editorial: falta {field}')
    for field in ('datos', 'anatomia', 'tecnica', 'concepto', 'diseno'):
        value = data.get(field)
        pairs = [value] if field in ('concepto', 'diseno') else value
        if not isinstance(pairs, list) or not all(
            isinstance(pair, list) and len(pair) == 2 and all(map(nonempty, pair)) for pair in pairs
        ):
            raise ValueError(f'editorial: pares de texto inválidos en {field}')
    if not isinstance(data.get('detalles'), list):
        raise ValueError('editorial: detalles debe ser una lista')
    for detail in data['detalles']:
        if not isinstance(detail, dict) or not nonempty(detail.get('titulo')):
            raise ValueError('editorial: falta título del detalle')
        crop = detail.get('recorte')
        if not (isinstance(crop, list) and len(crop) == 4
                and all(type(n) in (float, int) for n in crop)
                and 0 <= crop[0] < crop[2] <= 1 and 0 <= crop[1] < crop[3] <= 1):
            raise ValueError('editorial: recorte inválido')
    for key in ('anterior', 'siguiente'):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f'editorial: {key} debe ser un objeto')


def validate():
    for network in cfg.get('redes_sociales', []):
        if not network.get('nombre') or not external(network.get('url')):
            errors.append('config.json: cada red necesita nombre y URL HTTPS')
    if cfg.get('email') and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', cfg['email']):
        errors.append('config.json: correo inválido')
    for field in ('favicon', 'retrato'):
        if cfg.get(field) and not asset(cfg[field]):
            errors.append(f'config.json: no existe {field}')
    if cfg.get('retrato') and not cfg.get('retrato_alt', '').strip():
        errors.append('config.json: falta retrato_alt')
    for group, fields in {
        'colecciones': ('slug','titulo','descripcion'),
        'obras': ('slug','titulo','imagen','alt','coleccion','categoria'),
        'criaturas': ('slug','nombre','imagen','descripcion'),
    }.items():
        found = {}
        for path in sorted(Path('src/content', group).glob('*.json')):
            def fail(msg): errors.append(f'{path}: {msg}')
            try:
                d = json.loads(path.read_text())
                if not isinstance(d, dict):
                    raise ValueError('se esperaba un objeto JSON')
                d = normalize_entry(group,path,d)
                for field in fields:
                    if not isinstance(d.get(field), str) or not d[field].strip():
                        fail(f'falta {field} o está vacío')
                slug = d.get('slug', '')
                if not isinstance(slug, str) or not slug_pattern.fullmatch(slug):
                    fail('slug inválido; usa minúsculas, números y guiones')
                elif slug in found:
                    fail(f'slug duplicado: {slug}')
                else:
                    if group == 'colecciones':
                        if slug != path.stem: fail('el identificador fijo debe coincidir con el archivo de colección')
                    found[slug] = d
                    content_paths[group, slug] = path.as_posix()
                for key, value in d.items():
                    if key in ('oculta', 'destacada', 'draft', 'published'):
                        if not isinstance(value, bool): fail(f'{key} debe ser booleano')
                    elif key in ('orden','ancho','alto','sequenceNumber','sequenceTotal'):
                        if type(value) is not int or value < 0: fail(f'{key} debe ser un entero no negativo')
                    elif key == 'etiquetas':
                        if not isinstance(value,list) or not all(isinstance(x,str) for x in value): fail('etiquetas debe ser una lista de textos')
                    elif key == 'galeria':
                        if not isinstance(value,list) or not all(isinstance(item,dict) and asset(item.get('imagen')) and item.get('alt') and item.get('titulo') for item in value):
                            fail('galería inválida: usa imagen existente, alt y titulo')
                    elif key in ('enlaces','variantes'):
                        if not isinstance(value,list):
                            fail(f'{key} debe ser una lista')
                        else:
                            widths = set()
                            for row in value:
                                if not isinstance(row,dict):
                                    fail(f'{key}: se esperaba un objeto')
                                elif key == 'enlaces':
                                    if not external(row.get('url')) or not isinstance(row.get('titulo'),str) or not row['titulo'].strip():
                                        fail('enlace inválido: usa titulo y url HTTPS')
                                else:
                                    width = row.get('ancho')
                                    if not asset(row.get('imagen')) or type(width) is not int or width <= 0 or width in widths:
                                        fail('variante inválida: usa imagen existente y ancho positivo único')
                                    else:
                                        widths.add(width)
                    elif group == 'criaturas' and key == 'editorial':
                        validate_bestiary_editorial(value)
                    elif group == 'criaturas' and key == 'estadisticas_dnd':
                        validate_dnd_stats(value)
                    elif not isinstance(value,str):
                        fail(f'{key} debe ser texto')
                if d.get('imagen'):
                    if not asset(d['imagen']):
                        fail('imagen inexistente o fuera de public/')
                    elif not d.get('alt','').strip():
                        fail('falta texto alternativo')
                    else:
                        read_art(PUBLIC / d['imagen'])
                for variant in d.get('variantes',[]):
                    if isinstance(variant,dict) and asset(variant.get('imagen')):
                        read_art(PUBLIC / variant['imagen'])
                if group == 'colecciones' and d.get('imagen') and not d.get('alt','').strip():
                    fail('falta alt de la portada')
                if d.get('fecha'):
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', d['fecha']): raise ValueError('fecha: usa AAAA-MM-DD')
                    date.fromisoformat(d['fecha'])
                if bool(d.get('ancho')) != bool(d.get('alto')): fail('indica ancho y alto juntos')
                if group == 'obras':
                    if d.get('publicationDate'):
                        date.fromisoformat(d['publicationDate'])
                    if d.get('estado_publicacion','publicada') not in ('publicada','borrador'): fail('estado de publicación inválido')
                    if not d.get('sourceFile') and not d.get('fecha') and not re.fullmatch(r'[1-9][0-9]{3}',d.get('ano','')): fail('indica fecha o año de cuatro dígitos')
                    if d.get('ano') and (not re.fullmatch(r'[1-9][0-9]{3}',d['ano']) or (d.get('fecha') and d['fecha'][:4] != d['ano'])): fail('año inválido o distinto de la fecha')
                    if d.get('coleccion') not in groups['colecciones']: fail('colección inexistente')
                    if d.get('categoria') not in cfg['categorias'] + list(cfg['categorias_cms'].values()) + ['Ilustración','Escena','Estudio','Cómic']: fail('categoría inválida')
                if group == 'criaturas' and d.get('estado') and d['estado'] not in statuses:
                    fail('estado inválido: ' + ', '.join(statuses))
            except (ValueError, TypeError, AttributeError, UnicodeError, OSError) as exc:
                fail(str(exc))
        groups[group] = found
    if errors: raise SystemExit('\n'.join(errors))

TITLE = 'Ilustración digital de fantasía oscura y relatos contados en tinta.'
NAV = [('portafolio/','Portafolio'),('colecciones/','Colecciones'),('bestiario/','Bestiario'),('sobre/','Sobre'),('contacto/','Contacto')]
COLS = {}
routes = []

def arrow(direction='diagonal'):
    paths = {'diagonal': 'M3 9l6-6M4 3h5v5', 'left': 'M10 6H2m4-4L2 6l4 4', 'right': 'M2 6h8M6 2l4 4-4 4'}
    return f'<svg class="link-arrow" aria-hidden="true" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.3"><path d="{paths[direction]}"/></svg>'

def social(primary=False, show_handle=True):
    parts = []
    for index, network in enumerate(cfg.get('redes_sociales', [])):
        cls = 'cta' if primary and index == 0 else ''
        name = network['nombre']
        if show_handle and network.get('usuario'):
            name += ' · ' + network['usuario']
        parts.append(
            f'<a class="{cls}" href="{e(network["url"])}" target="_blank" '
            f'rel="noopener noreferrer">{e(name)}{arrow()}</a>'
        )
    return '<div class="social-links">' + ''.join(parts) + '</div>' if parts else ''

def link(path, label, cls='', direction=None):
    icon = arrow(direction) if direction else ''
    return f'<a class="{cls}" href="{e(url(path))}">{e(label)}{icon}</a>'

def page(path, title, description, body, image='', current=None, *, seo_title=None):
    current = path if current is None else current
    nav = ''.join(f'<a href="{e(url(p))}"{" aria-current=page" if current == p else ""}>{label}</a>' for p,label in NAV if p != 'bestiario/' or 'bestiario' in COLS)
    full = '@byjahr · Ilustración de fantasía oscura' if not path else f'{title} · @byjahr'
    full = seo_title or full
    absolute = SITE + url(path)
    meta = f'<link rel="canonical" href="{e(absolute)}"><meta property="og:url" content="{e(absolute)}">' if SITE and path != '404.html' else ''
    if image and SITE:
        meta += f'<meta property="og:image" content="{e(SITE + url(image))}">'
    if path == '404.html':
        meta += '<meta name="robots" content="noindex">'
    doc = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(full)}</title><meta name="description" content="{e(description)}">
<meta property="og:title" content="{e(full)}"><meta property="og:description" content="{e(description)}"><meta property="og:type" content="website"><meta property="og:locale" content="es_MX">{meta}
<link rel="icon" href="{url(cfg['favicon'])}"><link rel="stylesheet" href="{url('style.css')}"><script defer src="{url('site.js')}"></script></head>
<body><a class="skip" href="#contenido">Saltar al contenido</a><header class="mast"><div class="wrap">
{link('', '@byjahr','wordmark')}<nav class="desktop nav" aria-label="Principal">{nav}</nav>
<details class="mobile"><summary>Menú</summary><nav class="nav" aria-label="Principal móvil">{nav}</nav></details></div></header>
<main id="contenido" tabindex="-1" class="wrap">{body}</main>
<footer class="footer"><div class="wrap">{link('', '@byjahr','wordmark')}<span>Archivo de ilustración · Fantasía oscura</span><div>{social(show_handle=False) or link('contacto/','Contacto')}</div></div></footer></body></html>"""
    dest = OUT / (path if path.endswith('.html') else path + 'index.html')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(doc, encoding='utf-8')
    if path != '404.html': routes.append(path)

def head(kicker, title, desc=''):
    return f'<header class="page-head"><p class="eyebrow">{e(kicker)}</p><h1>{e(title)}</h1><p class="lede">{e(desc)}</p></header>'

def img(d, eager=False, cls='', sizes='(max-width: 740px) 94vw, 48vw', *, priority=False):
    if not d.get('imagen'): return ''
    variants = d.get('variantes', [])
    srcset = ', '.join(f'{url(v["imagen"])} {v["ancho"]}w' for v in variants)
    responsive = f' srcset="{e(srcset)}" sizes="{e(sizes)}"' if variants else ''
    dimensions = f' width="{d["ancho"]}" height="{d["alto"]}"' if d.get('ancho') and d.get('alto') else ''
    fetch = ' fetchpriority="high"' if priority else ''
    return f'<img{dimensions}{fetch} class="{cls}" src="{url(d["imagen"])}" alt="{e(d.get("alt") or d.get("descripcion",""))}" loading="{"eager" if eager else "lazy"}" decoding="async"{responsive}>'

def label(d): return d.get('titulo') or d['nombre']
def entrypath(d, beast=False): return ('bestiario/' if beast else 'portafolio/') + d['slug'] + '/'
def empty(msg): return f'<p class="empty">{e(msg)}</p>'

def collection_path(d):
    return 'bestiario/' if d['slug'] == 'bestiario' else f'colecciones/{d["slug"]}/'

def attr(d, field):
    if field == 'ano': return d.get('ano') or d.get('fecha','')[:4]
    return d.get(field,'') or ('Ilustración' if field == 'estado' else '')

def card(d, fields=(), beast=False, *, detail_text=False):
    attrs = ' '.join(f'data-{k}="{e(attr(d,k))}"' for k,_ in fields)
    metadata = [COLS.get(d.get('coleccion'),{}).get('titulo',''),attr(d,'ano'),d.get('categoria','')]
    if beast: metadata = [attr(d,k) for k in ('tipo','tamano','entorno','amenaza','estado')]
    prompt = f'<p class="card-prompt">{e(d["prompt"])}</p>' if d.get('prompt') else ''
    description = re.sub(r'\*([^*]+)\*', r'<em>\1</em>',
                         e(d.get('shortDescription') or d.get('descripcion', '')))
    return f'<article class="card" data-entry {attrs}>{img(d)}<p class="eyebrow">{e(" · ".join(filter(None,metadata)))}</p><h3>{link(entrypath(d,beast),label(d))}</h3>{prompt}<p>{description}</p></article>'

def gallery(items, fields=(), beast=False, empty_content='', *, detail_text=False):
    if not items:
        return empty_content
    controls = []
    for key, name in fields:
        options = sorted({attr(d, key) for d in items} - {''})
        if len(options) < 2:
            continue
        choices = [('', 'Todas' if key in ('coleccion', 'categoria') else 'Todos')]
        choices.extend((value, COLS[value]['titulo'] if key == 'coleccion' else value)
                       for value in options)
        buttons = ''.join(
            f'<label class="filter-chip"><input type="radio" name="{key}" value="{e(value)}"'
            f'{" checked" if not value else ""}><span>{e(label)}</span></label>'
            for value, label in choices
        )
        controls.append(f'<fieldset><legend>{e(name)}</legend><div class="filter-options">{buttons}</div></fieldset>')
    form = ''
    if controls:
        form = ('<form class="filters" data-filters hidden aria-label="Filtros de la galería">'
                + ''.join(controls)
                + '<p class="filter-count" data-count aria-live="polite"></p></form>'
                + '<p class="empty" data-no-results hidden>No hay coincidencias.</p>')
    return form + '<div class="grid">' + ''.join(card(d, fields, beast, detail_text=detail_text) for d in items) + '</div>'

def section(title, content, more='', kicker=''):
    return f'<section class="section"><p class="eyebrow">{e(kicker)}</p><div class="section-head"><h2>{e(title)}</h2>{more}</div>{content}</section>'

def index(cols):
    counts = {}
    for group, items in groups.items():
        if group not in ('obras', 'criaturas'):
            continue
        for item in items.values():
            if item.get('estado_publicacion', 'publicada') == 'publicada':
                collection = 'bestiario' if group == 'criaturas' else item['coleccion']
                counts[collection] = counts.get(collection, 0) + 1
    return ''.join(f'<a class="collection" href="{url(collection_path(d))}"><span class="eyebrow">{i:02}</span><h3>{e(label(d))}</h3><p>{e(d["descripcion"])}<br><span class="collection-count">{str(counts[d["slug"]]) + (" obra" if counts[d["slug"]] == 1 else " obras") if counts.get(d["slug"]) else "Próximamente"}</span></p><span class="arrow" aria-hidden="true">{arrow()}</span></a>' for i,d in enumerate(cols,1))

def textblocks(d, fields):
    return ''.join(f'<section><h2>{e(title)}</h2><p>{e(d[k])}</p></section>' for k,title in fields if d.get(k))

def work_title(work):
    return (work.get('prompt') if work['coleccion'] == 'inktober-2026' else None) or label(work)

def work_detail(works):
    series = {}
    for work in works:
        series.setdefault(work['coleccion'], []).append(work)
    for slug, members in series.items():
        collection = COLS[slug]
        name = label(collection)
        route = collection_path(collection)
        inktober = slug == 'inktober-2026'
        if all(work.get('sequenceNumber') for work in members):
            members.sort(key=lambda work: work['sequenceNumber'])
        for index, work in enumerate(members):
            title = work_title(work)
            number = work.get('sequenceNumber')
            total = work.get('sequenceTotal') or len(members)
            context = name
            if inktober and number:
                context += f' · Día {number}'
            elif not inktober and work.get('categoria') not in (None, '', name):
                context += f' · {work["categoria"]}'
            sequence = f'<span>Obra {number} de {total}</span>' if number else ''
            description = work.get('longDescription') or work.get('detailText') or work.get('descripcion', '')
            if description in {'Ilustración de Inktober 2026.', 'Ilustración de Caoz con Todo.'}:
                description = ''
            description_html = re.sub(r'\*([^*]+)\*', r'<em>\1</em>', e(description))
            intro = f'<p class="work-description">{description_html}</p>' if description else ''
            links = ''.join(f'<p><a href="{e(item["url"])}">{e(item["titulo"])}</a></p>' for item in work.get('enlaces',[]))
            metadata = [('Serie',name), ('Prompt',work.get('prompt') if inktober else ''),
                        ('Año',attr(work,'ano')), ('Técnica','Ilustración digital'),
                        ('Formato',work.get('formato')), ('Créditos',work.get('creditos'))]
            rows = ''.join(f'<div><dt>{field}</dt><dd>{e(value)}</dd></div>' for field,value in metadata if value)
            extra = textblocks(work, [('descripcion_ampliada','Sobre la obra'), ('aviso','Aviso de contenido')])
            def adjacent(position, relation, caption, direction):
                if not 0 <= position < len(members):
                    return ''
                neighbor = members[position]
                neighbor_title = f'Inktober {neighbor["sequenceNumber"]}' if inktober and neighbor.get('sequenceNumber') else work_title(neighbor)
                return (f'<a href="{url(entrypath(neighbor))}" rel="{relation}">'
                        f'<span>{caption}: {e(neighbor_title)}</span>{arrow(direction)}</a>')
            gallery_images = ''.join(
                f'<figure>{img(item)}<figcaption><a href="{url(item["imagen"])}" target="_blank" rel="noopener noreferrer">{e(item["titulo"])} · Ver a tamaño completo</a></figcaption></figure>'
                for item in work.get('galeria', [])
            )
            work_gallery = f'<section class="work-gallery" aria-label="Imágenes de la obra">{gallery_images}</section>' if gallery_images else ''
            count = len(members)
            index_text = f'Ver las {count} obras' if count > 1 else 'Ver colección'
            body = f"""
<article class="work">
  <nav class="work-return" aria-label="Volver a la colección">
    <a href="{url(route)}">{arrow('left')} Volver a {e(name)}</a>{sequence}
  </nav>
  <div class="work-layout">
    <div class="work-sidebar">
      <header class="work-title"><h1>{e(title)}</h1><p class="work-context">{e(context)}</p></header>
      <div class="work-info">{intro}{links}<dl class="work-facts">{rows}</dl>{extra}</div>
    </div>
    <figure class="work-image">
      {img(work,True,sizes='(max-width: 740px) 94vw, (max-width: 1400px) 62vw, 830px')}
      <figcaption class="work-actions">
        <a href="{url(work['imagen'])}" target="_blank" rel="noopener noreferrer">Ver a tamaño completo {arrow()}</a>
        <button data-share hidden type="button">Copiar enlace</button>
        <input data-share-url hidden readonly aria-label="Enlace de la obra">
        <span data-share-status role="status" aria-live="polite"></span>
      </figcaption>
    </figure>
  </div>
  {work_gallery}
  <section class="work-series">
    <h2>Dentro de la serie</h2><p>{e(name)}</p>
    <nav class="work-neighbors" aria-label="Navegación de la colección">
      {adjacent(index - 1,'prev','Obra anterior','left')}
      {link(route,index_text)}
      {adjacent(index + 1,'next','Obra siguiente','right')}
    </nav>
  </section>
</article>"""
            page(entrypath(work), f'{title} · {name}', description or context,
                 body, work['imagen'], 'portafolio/')

def dnd_stats(creature):
    stats = creature.get('estadisticas_dnd')
    if not stats:
        return ''
    facts = ''.join(f'<div><dt>{e(name)}</dt><dd>{e(value)}</dd></div>' for name, value in stats.get('datos', []))
    abilities = ''.join(
        f'<tr><th scope="row">{e(name)}</th><td>{score}</td><td>{e(modifier)}</td><td>{e(save)}</td></tr>'
        for name, score, modifier, save in stats['atributos']
    )
    groups = []
    for key, heading in (('rasgos', 'Rasgos'), ('acciones', 'Acciones'),
                         ('acciones_adicionales', 'Acciones adicionales'), ('reacciones', 'Reacciones')):
        if stats.get(key):
            entries = ''.join(f'<p><strong>{e(name)}.</strong> {e(text)}</p>' for name, text in stats[key])
            groups.append(f'<h3>{heading}</h3>{entries}')
    return f'''<section class="bestiary-section dnd-stats" id="estadisticas-dnd" aria-labelledby="dnd-title">
      <p class="eyebrow">Estadísticas de D&amp;D 5e</p>
      <h2 id="dnd-title">{e(label(creature))}</h2>
      <p class="dnd-classification">{e(stats['clasificacion'])}</p>
      <p class="dnd-credit">{e(stats['credito'])}</p>
      <dl class="dnd-facts">{facts}</dl>
      <table aria-label="Atributos">
        <thead><tr><th scope="col">Atributo</th><th scope="col">Puntuación</th><th scope="col">Modificador</th><th scope="col">Salvación</th></tr></thead>
        <tbody>{abilities}</tbody>
      </table>
      {''.join(groups)}
      <p class="dnd-running"><strong>Cómo dirigirlo.</strong> {e(stats['como_dirigirlo'])}</p>
    </section>'''


def bestiary_entry(creature, entries, index):
    editorial = creature['editorial']

    def facts(rows):
        return '<dl class="bestiary-facts">' + ''.join(
            f'<div><dt>{e(term)}</dt><dd>{e(value)}</dd></div>' for term, value in rows
        ) + '</dl>'

    def panel(section, cls):
        title, description = editorial[section]
        return f'<section class="bestiary-section {cls}"><h2>{e(title)}</h2><p>{e(description)}</p></section>'

    def zoom_link(image, title, content, cls=''):
        return (f'<a class="{cls}" href="{url(image)}" data-plate="{e(title)}">'
                f'{content}</a>')

    anatomy = ''.join(
        f'<li><span aria-hidden="true">{number:02}</span><h3>{e(title)}</h3><p>{e(description)}</p></li>'
        for number, (title, description) in enumerate(editorial['anatomia'], 1)
    )
    details = ''.join(
        f'<figure>{zoom_link(detail["imagen"], detail["titulo"], img({**detail, "alt": detail["titulo"]}))}'
        f'<figcaption>{e(detail["titulo"])}</figcaption></figure>'
        for detail in creature['detalles_renderizados']
    )
    neighbors = []
    for position, key in ((index - 1, 'anterior'), (index + 1, 'siguiente')):
        entry = editorial.get(key, {})
        if entry.get('slug'):
            target = next((item for item in entries if item['slug'] == entry['slug']), None)
        else:
            target = entries[position] if 0 <= position < len(entries) else None
        if target:
            neighbors.append(link(entrypath(target, True), label(target)))
        elif entry.get('titulo'):
            neighbors.append(f'<span class="eyebrow">{e(entry["titulo"])}</span>')
    title = label(creature)
    stats = dnd_stats(creature)
    stats_link = ('<a class="dnd-jump" href="#estadisticas-dnd">Ver estadísticas de D&amp;D 5e</a>'
                  if stats else '')
    main_image = img(creature, True, sizes='(max-width: 740px) 94vw, (max-width: 1376px) 56vw, 765px', priority=True)
    body = f"""
<article class="bestiary-entry">
  <div class="bestiary-hero">
    <header class="bestiary-heading">
      <p class="eyebrow">Bestiario / Registro {e(editorial['registro'])}</p>
      <h1>{e(title)}</h1>
      <p class="bestiary-opening">{e(editorial['apertura'])}</p>
    </header>
    <figure class="bestiary-plate">
      <div class="bestiary-plate-frame">{main_image}</div>
      <figcaption>{zoom_link(creature['imagen'], title, 'Ver lámina completa', 'bestiary-view-link')}</figcaption>
    </figure>
    <div class="bestiary-summary">
      <p>{e(creature['descripcion'])}</p>
      {facts(editorial['datos'])}
      {stats_link}
    </div>
  </div>
  {panel('concepto', 'bestiary-concept')}
  <section class="bestiary-section"><h2>Anatomía funcional</h2><ol class="bestiary-anatomy">{anatomy}</ol></section>
  <div class="bestiary-design">
    {panel('diseno', '')}
    {facts(editorial['tecnica'])}
  </div>
  <section class="bestiary-section"><h2>Detalles de la lámina</h2><div class="bestiary-details">{details}</div></section>
  {stats}
  <nav class="bestiary-end" aria-label="Navegación del Bestiario">
    {link('bestiario/', 'Volver al Bestiario', 'cta', 'left')}
    {''.join(neighbors)}
    <button data-share hidden type="button">Compartir registro</button>
    <input data-share-url hidden readonly aria-label="Enlace del registro">
    <span data-share-status role="status"></span>
  </nav>
  <dialog class="bestiary-viewer" aria-labelledby="plate-title">
    <div class="bestiary-viewer-tools">
      <h2 id="plate-title"></h2>
      <button type="button" data-plate-zoom aria-pressed="false">Ampliar</button>
      <form method="dialog"><button autofocus>Cerrar</button></form>
    </div>
    <div class="bestiary-viewer-frame">
      <div class="bestiary-viewer-body" tabindex="0" aria-label="Lámina ampliable"><img alt=""></div>
    </div>
  </dialog>
</article>"""
    page(entrypath(creature, True), title, editorial.get('seo_descripcion', creature['descripcion']),
         body, creature['imagen'], 'bestiario/', seo_title=editorial.get('seo_titulo'))

def detail(items, beast=False):
    for i,d in enumerate(items):
        if beast and d.get('editorial'):
            bestiary_entry(d, items, i)
            continue
        p = entrypath(d,beast)
        section_name, section_path = ('Bestiario','bestiario/') if beast else ('Portafolio','portafolio/')
        if beast:
            intro = d.get('intro') or d['descripcion']
            fields = [('fisico','Descripción física'),('comportamiento','Comportamiento'),('habitat','Hábitat'),('leyenda','Historia o leyenda'),('habilidades','Habilidades'),('debilidades','Debilidades'),('senales','Señales de su presencia'),('uso','Uso en una historia o campaña'),('rasgos','Rasgos'),('acciones','Acciones'),('estadisticas','Homebrew original · compatible con 5e')]
            facts = [('tipo','Tipo'),('tamano','Tamaño'),('entorno','Entorno'),('amenaza','Amenaza o desafío'),('estado','Estado'),('creditos','Créditos'),('fecha','Fecha')]
        else:
            intro = d.get('descripcion','')
            fields = [('descripcion_ampliada','Sobre la obra')]
            facts = [('formato','Formato'),('creditos','Créditos'),('ano','Año'),('tecnica','Técnica'),('categoria','Categoría'),('personaje','Personaje'),('campana','Temporada o campaña'),('fecha','Fecha'),('prompt','Prompt de Inktober')]
        defs = ''.join(f'<dt>{title}</dt><dd>{e(attr(d,k))}</dd>' for k,title in facts if attr(d,k))
        if not beast:
            col = COLS[d['coleccion']]
            defs += f'<dt>Colección</dt><dd>{link(collection_path(col),label(col))}</dd>'
        related = ''.join(f'<li><a href="{e(x["url"])}">{e(x["titulo"])}</a></li>' for x in d.get('enlaces',[]))
        if not beast:
            others = [candidate for candidate in items if candidate is not d and
                      (candidate['coleccion'] == d['coleccion'] or
                       set(candidate.get('etiquetas', [])) & set(d.get('etiquetas', [])) or
                       (d.get('personaje') and candidate.get('personaje') == d['personaje']))][:3]
            if others:
                related += ''.join(f'<li>{link(entrypath(candidate),label(candidate))}</li>' for candidate in others)
        share = '<button data-share hidden type="button">Copiar enlace</button><input data-share-url hidden readonly aria-label="Enlace de la ficha"><p data-share-status role="status"></p>'
        pager = ''.join(link(entrypath(items[j],beast), prefix + label(items[j]), direction=direction) for j,prefix,direction in [(i-1,'Anterior: ','left'),(i+1,'Siguiente: ','right')] if 0 <= j < len(items))
        desc = f'<p>{e(d["descripcion"])}</p>' if beast and d.get('intro') and d['intro'] != d['descripcion'] else ''
        if d.get('aviso'):
            desc += f'<p class="empty"><strong>Aviso de contenido:</strong> {e(d["aviso"])}</p>'
        enlarged = f'<a class="art-link" href="{url(d["imagen"])}" target="_blank" rel="noopener noreferrer">{img(d,True)}<span>Ver imagen a tamaño completo {arrow()}</span></a>'
        stats = dnd_stats(d) if beast else ''
        stats_link = ('<a class="dnd-jump" href="#estadisticas-dnd">Ver estadísticas de D&amp;D 5e</a>'
                      if stats else '')
        page(p,label(d),d.get('descripcion') or label(d),
             head(section_name,label(d),intro) + f'<div class="detail">{enlarged}<div class="prose">{desc}<dl>{defs}</dl>{stats_link}{textblocks(d,fields)}{f"<ul>{related}</ul>" if related else ""}{share}</div></div>{stats}<nav class="pager" aria-label="Entre fichas">{link(section_path,"Volver a " + section_name)}{pager}</nav>',
             d['imagen'],section_path)

def latest_entry(works, beasts):
    candidates = {
        content_paths[group, item['slug']]: (item, is_creature)
        for group, items, is_creature in (('obras', works, False), ('criaturas', beasts, True))
        for item in items
    }
    # Use the commit that added the entry so edits do not change the featured work.
    try:
        history = subprocess.run(
            ['git', 'log', '--root', '--diff-filter=A', '--format=', '--name-only',
             'HEAD', '--', 'src/content/obras', 'src/content/criaturas'],
            capture_output=True, check=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        history = None
    if history:
        for path in history.stdout.splitlines():
            if path in candidates:
                return candidates[path]
    return next(iter(candidates.values()), (None, False))


def build():
    global COLS
    if OUT.is_symlink(): raise SystemExit('dist no puede ser un enlace simbólico')
    if OUT.exists(): shutil.rmtree(OUT)
    shutil.copytree(PUBLIC,OUT,ignore=shutil.ignore_patterns('.gitkeep','.DS_Store','images','uploads'))
    cols = [x for x in groups['colecciones'].values() if not x.get('oculta')]
    order = ['bestiario','caoz-con-todo','inktober-2026','fanart','originales']
    cols.sort(key=lambda x: (x.get('orden', order.index(x['slug']) if x['slug'] in order else len(order)),label(x)))
    COLS = {x['slug']:x for x in cols}
    works = sorted([d for d in groups['obras'].values() if d['coleccion'] in COLS and d.get('estado_publicacion','publicada') == 'publicada'], key=lambda d: (d.get('orden',0) if d['coleccion'] == 'inktober-2026' else -d.get('orden',0), d.get('fecha') or attr(d,'ano')), reverse=True)
    beasts = sorted([d for d in groups['criaturas'].values()
                     if d.get('estado_publicacion','publicada') == 'publicada'], key=lambda d: (d.get('orden', 0), label(d))) if 'bestiario' in COLS else []
    for item in cols + works + beasts:
        if not item.get('imagen'):
            continue
        collection = item.get('coleccion') or ('bestiario' if item in beasts else item['slug'])
        folder = Path('images/artworks') / collection
        prefix = 'portada-' if item in cols else 'criatura-' if item in beasts else ''
        stem = f"{collection}-{prefix}{item['slug']}"
        art = read_art(PUBLIC / item['imagen'])
        if item in beasts and item.get('editorial'):
            item['detalles_renderizados'] = []
            for number, detail_data in enumerate(item['editorial']['detalles'], 1):
                x0, y0, x1, y1 = detail_data['recorte']
                crop = art.crop((round(x0 * art.width), round(y0 * art.height),
                                 round(x1 * art.width), round(y1 * art.height)))
                copies = export_art(crop, OUT / folder, f'{stem}-detalle-{number}')
                name, width, height = copies[-1]
                item['detalles_renderizados'].append(dict(
                    titulo=detail_data['titulo'], imagen=(folder / name).as_posix(), ancho=width, alto=height,
                    variantes=[dict(imagen=(folder / name).as_posix(), ancho=w) for name,w,_ in copies],
                ))
        for number, gallery_image in enumerate(item.get('galeria', []), 1):
            copies = export_art(read_art(PUBLIC / gallery_image['imagen']), OUT / folder, f'{stem}-galeria-{number}')
            name, width, height = copies[-1]
            gallery_image.update(imagen=(folder / name).as_posix(), ancho=width, alto=height,
                                 variantes=[dict(imagen=(folder / name).as_posix(), ancho=w) for name,w,_ in copies])
        variants = export_art(art, OUT / folder, stem)
        filename, item['ancho'], item['alto'] = variants[-1]
        item['imagen'] = (folder / filename).as_posix()
        item['variantes'] = [dict(imagen=(folder / name).as_posix(),ancho=w) for name,w,_ in variants]
    featured, is_creature = latest_entry(works, beasts)
    plate = ''
    if featured:
        target = url(entrypath(featured, is_creature))
        plate = (f'<figure><a href="{e(target)}" aria-label="{e(label(featured))}">'
                 f'{e(label(featured))}{img(featured, True)}</a></figure>')
    hero_class = "hero" if featured else "hero hero-text"
    home = f'<section class="{hero_class}"><div><p class="eyebrow">Archivo visual · Fantasía oscura</p><h1>@byjahr</h1><p class="lede">{TITLE}</p>{link("portafolio/","Explorar portafolio","cta","diagonal")}</div>{plate}</section>'
    home += section('Colecciones',index(cols) or empty('No hay colecciones publicadas.'),link('colecciones/','Ver índice',direction='diagonal'),'01 / Índice')
    if works: home += section('Obras recientes',gallery(works[:3], detail_text=True),link('portafolio/','Ver portafolio',direction='diagonal'),'02 / Portafolio')
    if 'bestiario' in COLS:
        home += section('Bestiario','<div class="band"><p class="lede">Un archivo de criaturas originales, de la primera ilustración a la ficha completa.</p>' + link('bestiario/','Abrir el Bestiario','cta','diagonal') + '</div>',kicker='03 / Fichas de campo')
    home += section('Sigue el proceso',f'<p>{e(cfg["redes"])}</p>' + social(True))
    page('', '@byjahr', cfg['descripcion'],home,featured['imagen'] if featured else '')
    page('portafolio/','Portafolio',TITLE,head('Archivo visual','Portafolio','Explora todas las ilustraciones publicadas.') + gallery(works,[('coleccion','Colección')],empty_content=empty('El archivo está comenzando a tomar forma. Las primeras ilustraciones se publicarán aquí muy pronto.')))
    page('colecciones/','Colecciones','Índice de colecciones de @byjahr.',head('Índice del archivo','Colecciones') + index(cols))
    for col in cols:
        if col['slug']=='bestiario': continue
        p = collection_path(col)
        page(p,label(col),col['descripcion'],head('Colecciones',label(col),col['descripcion']) + img(col,True,'portrait') + gallery([d for d in works if d['coleccion']==col['slug']],empty_content=empty(col['vacio']) if col.get('vacio') else ''),col.get('imagen',''),'colecciones/')
    col = COLS.get('bestiario')
    if col:
        illustrations = [d for d in works if d['coleccion']=='bestiario']
        extra = section('Ilustraciones del Bestiario',gallery(illustrations)) if illustrations else ''
        page('bestiario/',label(col),col['descripcion'],head('Fichas de campo',label(col),col['descripcion']) + img(col,True,'portrait') + gallery(beasts,[('tipo','Tipo'),('tamano','Tamaño'),('entorno','Entorno'),('amenaza','Amenaza'),('estado','Estado')],True,empty(col['vacio']) + ('' if beasts else '<p>El Bestiario reunirá criaturas originales ilustradas en tinta, desde sus primeros avistamientos hasta sus fichas completas de campo.</p>')) + extra,col.get('imagen',''))
    work_detail(works)
    detail(beasts,True)
    profile = textblocks(cfg, [('bio','Biografía'),('declaracion','Declaración artística')])
    profile += f'<blockquote lang="en">{e(cfg["lema"])}</blockquote>'
    profile += textblocks(cfg, [('influencias','Influencias')])
    profile += f'<section><h2>Técnica y proceso</h2><p>{e(cfg["proceso"])}</p><p>{e(cfg["proceso_continuacion"])}</p></section>'
    profile += f'<section><h2>Contacto profesional</h2><p>{e(cfg["contacto_profesional"])}</p>{social(True)}</section>'
    page('sobre/','Sobre el proyecto',cfg['introduccion'],head('El artista','Sobre el proyecto',cfg['introduccion']) + f'<div class="prose">{profile}</div>')
    contact = f'<div class="prose">{social(True)}<p>{e(cfg["comisiones"])}</p></div>'
    page('contacto/','Contacto',cfg['contacto'],head('Correspondencia','Contacto',cfg['contacto']) + contact)
    page('404.html','Página no encontrada','No encontramos esta página.',head('Error 404','Lámina extraviada','Esta página no está en el archivo.') + link('portafolio/','Regresar al portafolio','cta'))
    (OUT/'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(f'<url><loc>{xml(SITE+url(p))}</loc></url>' for p in routes if SITE) + '</urlset>\n')
    (OUT/'robots.txt').write_text(f'User-agent: *\nAllow: /\n' + (f'Sitemap: {SITE}{url("sitemap.xml")}\n' if SITE else ''))
    (OUT/'.nojekyll').touch()
    print(f'{len(routes)} rutas y 404 generadas en {OUT}/ (base {BASE})')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['validate','build'])
    args = parser.parse_args()
    validate()
    print('Contenido válido.')
    if args.command == 'build': build()
