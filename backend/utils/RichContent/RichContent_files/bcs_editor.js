/* BCS-style rich content workbench.
 * Data model is still Ozon raShowcase / raTextBlock JSON so the existing
 * publish pipeline keeps working. This file only owns the editing surface.
 */
(function () {
  'use strict';

  var API = '/api/rich_content';
  var MAX_WIDGETS = 120;
  var state = {
    content: [],
    version: 0.3,
    selected: -1,
    view: 'desktop',
    product: { title: '', description: '', attributes: {} },
    dropIndex: -1,
    undo: [],
    busy: false
  };

  var TYPE_LABELS = {
    roll: '图片', billboard: '图文', chess: '左右图文',
    tileXL: '双组图文', tileL: '三组图文', tileM: '四组图文',
    tileSecondary: '图标图文'
  };
  var TYPE_HINTS = {
    roll: '单图或多图横排，适合商品主图',
    billboard: '图片叠加标题与说明，适合活动图文',
    chess: '图片与文字左右交替',
    tileXL: '两张大图并排展示',
    tileL: '三张图并排展示',
    tileM: '四张图两行展示',
    tileSecondary: '四张图带标题与说明'
  };

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
    });
  }
  function clone(value) { return JSON.parse(JSON.stringify(value)); }
  function uid() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 7); }

  var ICONS = {
    image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9" r="1.5"/><path d="m21 15-5-5L5 21"/>',
    textImage: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9h5M7 13h5M7 17h3"/><rect x="14" y="9" width="4" height="5" rx=".5"/>',
    leftRight: '<rect x="3" y="4" width="7" height="16" rx="1"/><path d="M14 8h7M14 12h7M14 16h4"/>',
    grid2: '<rect x="3" y="4" width="8" height="16" rx="1"/><rect x="13" y="4" width="8" height="16" rx="1"/>',
    grid3: '<rect x="3" y="4" width="5" height="16" rx="1"/><rect x="10" y="4" width="5" height="16" rx="1"/><rect x="17" y="4" width="4" height="16" rx="1"/>',
    grid4: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    iconGrid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><path d="M6.5 6.5h.01M17.5 6.5h.01M6.5 17.5h.01M17.5 17.5h.01"/>',
    text: '<path d="M5 6h14M5 11h14M5 16h9M5 21h5"/>',
    list: '<path d="M9 6h12M9 12h12M9 18h12"/><circle cx="4.5" cy="6" r="1"/><circle cx="4.5" cy="12" r="1"/><circle cx="4.5" cy="18" r="1"/>',
    video: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3z"/>',
    table: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10M15 10v10"/>',
    up: '<path d="m6 15 6-6 6 6"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5h10"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v5M14 11v5"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    layout: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M10 10v10"/>'
  };
  function icon(name) {
    return '<svg viewBox="0 0 24 24" aria-hidden="true" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[name] || '') + '</svg>';
  }

  var MODULES = [
    { kind: 'roll', name: '图片', icon: 'image' },
    { kind: 'textImage', name: '图文', icon: 'textImage' },
    { kind: 'chess', name: '左右图文', icon: 'leftRight' },
    { kind: 'grid2', name: '双组图文', icon: 'grid2' },
    { kind: 'grid3', name: '三组图文', icon: 'grid3' },
    { kind: 'grid4', name: '四组图文', icon: 'grid4' },
    { kind: 'iconGrid', name: '图标图文', icon: 'iconGrid' },
    { kind: 'text', name: '文本', icon: 'text' },
    { kind: 'list', name: '列表', icon: 'list' },
    { kind: 'video', name: '视频', icon: 'video' },
    { kind: 'table', name: '表格', icon: 'table' }
  ];

  function richNode(value, size, align) {
    if (value && typeof value === 'object') return value;
    return {
      items: [{ type: 'text', content: String(value == null ? '' : value) }],
      size: size || 'size2',
      align: align || 'left',
      color: 'color1'
    };
  }
  function readRich(node) {
    if (node == null) return '';
    if (typeof node === 'string') return node;
    if (Array.isArray(node.items)) {
      return node.items.map(function (item) {
        return typeof item === 'string' ? item : (item && item.content) || '';
      }).join('\n');
    }
    return node.content || node.text || '';
  }
  function richHtml(value) {
    var lines = String(value == null ? '' : value).split(/\r?\n/);
    var html = '', inList = false, paragraph = [];
    function flushParagraph() {
      if (paragraph.length) {
        html += '<p>' + paragraph.map(esc).join('<br>') + '</p>';
        paragraph = [];
      }
    }
    lines.forEach(function (line) {
      var trimmed = line.trim();
      var bullet = /^[•·\-*]\s+/.test(trimmed);
      if (bullet) {
        flushParagraph();
        if (!inList) { html += '<ul>'; inList = true; }
        html += '<li>' + esc(trimmed.replace(/^[•·\-*]\s+/, '')) + '</li>';
      } else {
        if (inList) { html += '</ul>'; inList = false; }
        if (trimmed === '') flushParagraph();
        else paragraph.push(line);
      }
    });
    flushParagraph();
    if (inList) html += '</ul>';
    return html || '<p style="color:#aab3c0">在右侧输入内容</p>';
  }

  function ensureImg(img) {
    if (!img) return { src: '' };
    if (typeof img === 'string') return { src: img };
    return img;
  }
  function imgSrc(block) {
    if (!block) return '';
    if (typeof block.img === 'string') return block.img;
    return (block.img && block.img.src) || '';
  }
  function cellText(cell) {
    if (!cell) return '';
    if (Array.isArray(cell.items)) {
      return cell.items.filter(function (item) { return item && item.type === 'text'; })
        .map(function (item) { return item.content || ''; }).join('');
    }
    return readRich(cell);
  }
  function makeCell(text) {
    return { items: [{ type: 'text', content: String(text == null ? '' : text) }], contentAlign: 'left' };
  }
  function toOfficialWidget(widget) {
    var w = clone(widget);
    if (w.widgetName === 'raTable') {
      var rows = (w.rows || []).map(function (row) { return (row || []).map(makeCell); });
      var head = w.header && rows.length ? rows.shift() : [];
      return {
        widgetName: 'raTable',
        title: w.title || richNode('', 'size4'),
        table: { head: head, body: rows }
      };
    }
    if (w.widgetName === 'list') {
      return {
        widgetName: 'list', theme: w.theme || 'bullet',
        blocks: (w.items || []).map(function (item) {
          if (typeof item === 'string') return { title: richNode('', 'size4'), text: richNode(item) };
          var block = { title: richNode((item && item.title) || '', 'size4'), text: richNode((item && item.text) || '') };
          if (item && item.img && (item.img.src || typeof item.img === 'string')) block.img = item.img;
          return block;
        })
      };
    }
    if (w.widgetName === 'raVideo') {
      var url = w.url || '';
      var yt = url.match(/(?:youtube\.com\/watch\?v=|youtu\.be\/)([\w-]+)/);
      if (yt) return { widgetName: 'raVideo', type: 'youtube', id: yt[1], sources: [], width: 300, height: 168 };
      return {
        widgetName: 'raVideo', type: 'embedded',
        sources: url ? [{ type: 'video/mp4', src: url }] : [],
        width: 300, height: 168
      };
    }
    if (w.widgetName === 'raTextBlock') {
      w.theme = w.theme || 'primary';
      w.padding = w.padding || 'type2';
      w.gapSize = w.gapSize || 'm';
    }
    return w;
  }
  function normalizeWidget(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    var w = clone(raw);
    if (w.widgetName === 'raShowcase') {
      w.blocks = Array.isArray(w.blocks) ? w.blocks : [];
      if (!w.type) w.type = w.blocks.length > 1 ? 'tileM' : 'roll';
      if (!TYPE_LABELS[w.type]) w.type = 'roll';
      w.blocks = w.blocks.map(function (block) {
        block = block && typeof block === 'object' ? block : {};
        block.img = ensureImg(block.img);
        block.title = richNode(block.title || '');
        block.text = richNode(block.text || '');
        return block;
      });
      if (!w.blocks.length) w.blocks.push({ img: { src: '' }, title: richNode(''), text: richNode('') });
    } else if (w.widgetName === 'raTextBlock') {
      w.title = richNode(w.title || '');
      w.text = richNode(w.text || '');
    } else if (w.widgetName === 'raTable') {
      if (w.table && typeof w.table === 'object') {
        var head = Array.isArray(w.table.head) ? w.table.head : [];
        var body = Array.isArray(w.table.body) ? w.table.body : [];
        w.header = head.length > 0;
        w.rows = (w.header ? [head] : []).concat(body).map(function (row) {
          return (Array.isArray(row) ? row : []).map(cellText);
        });
      }
      w.rows = Array.isArray(w.rows) && w.rows.length ? w.rows : [['', '', ''], ['', '', ''], ['', '', '']];
      w.header = !!w.header;
    } else if (w.widgetName === 'list') {
      if (Array.isArray(w.blocks)) {
        w.items = w.blocks.map(function (block) {
          block = block && typeof block === 'object' ? block : {};
          return { title: readRich(block.title), text: readRich(block.text), img: block.img || null };
        });
      }
      w.items = Array.isArray(w.items) && w.items.length ? w.items : [{ title: '', text: '' }];
      w.theme = w.theme || 'bullet';
    } else if (w.widgetName === 'raVideo') {
      if (w.type === 'youtube' && w.id) w.url = 'https://www.youtube.com/watch?v=' + w.id;
      else if (!w.url) w.url = (w.sources && w.sources[0] && w.sources[0].src) || '';
      w.videoType = w.videoType || (w.type === 'youtube' ? 'youtube' : (w.type === 'embedded' ? 'embedded' : 'auto'));
    } else if (w.widgetName === 'raIconGrid') {
      w = {
        widgetName: 'raShowcase', type: 'tileSecondary',
        blocks: (w.items || []).map(function (it) {
          return { img: { src: it.icon || '' }, title: richNode(it.title || ''), text: richNode(it.text || '') };
        })
      };
    }
    return w;
  }
  function normalizeDocument(input) {
    if (typeof input === 'string') input = JSON.parse(input);
    if (Array.isArray(input)) {
      if (input.length && input[0] && input[0].widgetName) input = { content: input, version: 0.3 };
      else if (input.length === 1 && input[0] && input[0].content) input = input[0];
      else throw new Error('JSON 数组里没有可用模块');
    }
    if (!input || typeof input !== 'object') throw new Error('JSON 不是对象');
    if (!Array.isArray(input.content)) {
      if (input.widgetName) input = { content: [input], version: 0.3 };
      else throw new Error('缺少 content 数组');
    }
    var content = input.content.map(normalizeWidget).filter(Boolean);
    if (content.length > MAX_WIDGETS) throw new Error('模块数量超过 ' + MAX_WIDGETS + ' 个');
    return { content: content, version: Number(input.version) || 0.3 };
  }

  function createWidget(kind) {
    if (kind === 'text') {
      return normalizeWidget({
        widgetName: 'raTextBlock',
        title: richNode('标题', 'size5'),
        text: richNode('在这里输入正文。\n\n• 卖点一\n• 卖点二', 'size2')
      });
    }
    if (kind === 'table') {
      return normalizeWidget({
        widgetName: 'raTable', header: true,
        rows: [['参数', '数值'], ['', ''], ['', '']]
      });
    }
    if (kind === 'list') {
      return normalizeWidget({
        widgetName: 'list', theme: 'bullet',
        items: [
          { title: '', text: '要点一' },
          { title: '', text: '要点二' },
          { title: '', text: '要点三' }
        ]
      });
    }
    if (kind === 'video') {
      return normalizeWidget({ widgetName: 'raVideo', url: '', videoType: 'auto' });
    }
    if (kind === 'iconGrid') {
      return normalizeWidget({
        widgetName: 'raShowcase', type: 'tileSecondary',
        blocks: [
          { img: { src: '' }, title: richNode('特性一'), text: richNode('说明') },
          { img: { src: '' }, title: richNode('特性二'), text: richNode('说明') },
          { img: { src: '' }, title: richNode('特性三'), text: richNode('说明') },
          { img: { src: '' }, title: richNode('特性四'), text: richNode('说明') }
        ]
      });
    }
    var type = {
      roll: 'roll', textImage: 'billboard', chess: 'chess',
      grid2: 'tileXL', grid3: 'tileL', grid4: 'tileM'
    }[kind] || 'roll';
    var count = { tileXL: 2, tileL: 3, tileM: 4 }[type] || 1;
    var blocks = [];
    for (var i = 0; i < count; i += 1) {
      blocks.push({ img: { src: '' }, title: richNode(''), text: richNode('') });
    }
    return normalizeWidget({ widgetName: 'raShowcase', type: type, blocks: blocks });
  }

  function demoBanner() {
    var svg = "<svg xmlns='http://www.w3.org/2000/svg' width='1200' height='460' viewBox='0 0 1200 460'>" +
      "<defs><pattern id='p' width='7' height='7' patternUnits='userSpaceOnUse'><rect width='7' height='7' fill='#17181b'/><path d='M0 7L7 0' stroke='#24252a' stroke-width='2'/></pattern></defs>" +
      "<rect width='1200' height='460' fill='url(#p)'/>" +
      "<g fill='none' stroke='#d97822' stroke-width='4' stroke-linejoin='round'>" +
      "<path d='M170 100h260l26 34v196H144V126z'/><path d='M495 100h250l26 34v196H495z'/><path d='M810 100h240l26 34v196H784V126z'/>" +
      "</g>" +
      "<g fill='#f2f2f2' font-family='Arial,Helvetica,sans-serif' font-weight='700' text-anchor='middle'>" +
      "<text x='330' y='222' font-size='96'>M</text><text x='640' y='222' font-size='96'>L</text><text x='935' y='222' font-size='96'>XL</text>" +
      "</g>" +
      "<g fill='#fff' font-family='Arial,Helvetica,sans-serif' font-size='30' text-anchor='middle'>" +
      "<text x='330' y='275'>18-24 CM</text><text x='640' y='275'>24-30 CM</text><text x='935' y='275'>30-40 CM</text>" +
      "</g>" +
      "<text x='600' y='405' fill='#e5484d' font-family='Arial,Helvetica,sans-serif' font-size='35' font-weight='600' text-anchor='middle' letter-spacing='2'>БРЕНД ПРОВЕРЕН • ОРИГИНАЛ</text>" +
      "</svg>";
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  }

  function demoDocument() {
    return normalizeDocument({
      version: 0.3,
      content: [
        {
          widgetName: 'raShowcase', type: 'billboard',
          blocks: [{ img: { src: demoBanner() }, title: richNode(''), text: richNode('') }]
        },
        {
          widgetName: 'raTextBlock',
          title: richNode('JINGBA Налокотник с фиксацией и массажным эффектом (Размер M)', 'size5'),
          text: richNode('Надежная защита локтевого сустава JINGBA, сочетающая функциональность ортопедического бандажа и комфорт спортивного инвентаря. Модель в размере M разработана для эффективной поддержки при тренировках.\n\n• Трехмерная стабилизация: анатомическая конструкция надежно фиксирует сустав, предотвращая вывихи и чрезмерное смещение.\n• Технология микро-массажа: эластичный материал из нейлона и латекса стимулирует кровообращение, способствуя быстрому восстановлению.\n• Регулируемая посадка: встроенный подвяз обеспечивает индивидуальный размер и надежную защиту от сползания во время движения.\n• Универсальность применения: идеален как для активных видов спорта (бокс, кроссфит), так и для реабилитации после травм.', 'size2')
        }
      ]
    });
  }

  function documentPayload() {
    return { content: state.content.map(toOfficialWidget), version: 0.3 };
  }

  function setStatus(text, isError) {
    var el = $('#toolStatus');
    if (!el) return;
    el.textContent = text || '';
    el.style.color = isError ? '#e5484d' : '#8993a1';
  }
  var toastTimer = 0;
  function toast(message, isError) {
    var el = $('#toast');
    el.textContent = message;
    el.classList.toggle('error', !!isError);
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('show'); }, 2400);
  }

  function snapshot() {
    state.undo.push(JSON.stringify(documentPayload()));
    if (state.undo.length > 40) state.undo.shift();
  }
  function undo() {
    if (!state.undo.length) return;
    var previous = normalizeDocument(JSON.parse(state.undo.pop()));
    state.content = previous.content;
    state.selected = Math.min(state.selected, state.content.length - 1);
    renderAll();
  }

  function moduleMeta(widget) {
    if (!widget) return { name: '模块', icon: 'text' };
    if (widget.widgetName === 'raShowcase') {
      var label = TYPE_LABELS[widget.type] || '图片';
      var found = MODULES.filter(function (m) {
        return (m.kind === 'roll' && widget.type === 'roll') ||
          (m.kind === 'chess' && widget.type === 'chess') ||
          (m.kind === 'grid2' && widget.type === 'tileXL') ||
          (m.kind === 'grid3' && widget.type === 'tileL') ||
          (m.kind === 'grid4' && widget.type === 'tileM') ||
          (m.kind === 'iconGrid' && widget.type === 'tileSecondary');
      })[0];
      return { name: label, icon: found ? found.icon : 'image' };
    }
    if (widget.widgetName === 'raTextBlock') return { name: '文本', icon: 'text' };
    if (widget.widgetName === 'list' || widget.widgetName === 'raList') return { name: '列表', icon: 'list' };
    if (widget.widgetName === 'raTable') return { name: '表格', icon: 'table' };
    if (widget.widgetName === 'raVideo') return { name: '视频', icon: 'video' };
    if (widget.widgetName === 'raIconGrid') return { name: '图标图文', icon: 'iconGrid' };
    return { name: '模块', icon: 'text' };
  }

  function renderModuleList() {
    $('#moduleList').innerHTML = MODULES.map(function (m) {
      return '<div class="module" draggable="true" data-kind="' + m.kind + '" title="' + esc(m.name) + '">' +
        '<span class="m-icon">' + icon(m.icon) + '</span>' +
        '<span class="m-name">' + esc(m.name) + '</span>' +
        '<button class="m-add" type="button" data-add="' + m.kind + '" aria-label="添加">+</button>' +
        '</div>';
    }).join('');
  }

  function renderUsed() {
    var list = $('#usedList');
    var total = state.content.length;
    $('#usedCount').textContent = String(total);
    if (!total) {
      list.innerHTML = '<div class="used-empty">还没有模块。从上方点击或拖入画布开始。</div>';
      return;
    }
    list.innerHTML = state.content.map(function (w, i) {
      var meta = moduleMeta(w);
      var count = w.widgetName === 'raShowcase' && w.blocks ? w.blocks.length : '';
      return '<div class="used-item" draggable="true" data-used="' + i + '">' +
        '<span class="dots">⠿</span>' +
        '<span class="used-name">' + esc(meta.name) + '</span>' +
        (count ? '<span class="used-count">' + count + '</span>' : '') +
        '<button class="mini" type="button" data-used-copy="' + i + '" title="复制">' + icon('copy') + '</button>' +
        '<button class="mini del" type="button" data-used-del="' + i + '" title="删除">' + icon('trash') + '</button>' +
        '</div>';
    }).join('');
  }

  function imageHtml(src, className, alt) {
    if (src) {
      return '<img class="' + (className || 'w-img') + '" src="' + esc(src) + '" alt="' + esc(alt || '') + '" loading="lazy" onerror="this.style.opacity=\'0.25\'">';
    }
    return '<div class="img-empty ' + (className || '') + '">' + icon('image') + '<span>上传图片</span></div>';
  }

  function showcaseHtml(w) {
    var blocks = w.blocks || [];
    if (w.type === 'billboard') {
      return blocks.map(function (b) {
        var title = readRich(b.title), text = readRich(b.text);
        return '<div class="w-billboard">' + imageHtml(imgSrc(b), '', title) +
          ((title || text) ? '<div class="bill-overlay"><h4>' + esc(title) + '</h4><p>' + esc(text) + '</p></div>' : '') +
          '</div>';
      }).join('');
    }
    if (w.type === 'chess') {
      return blocks.map(function (b, i) {
        return '<div class="w-chess' + (i % 2 ? ' reverse' : '') + '">' +
          '<div class="chess-text"><h4>' + esc(readRich(b.title)) + '</h4><p>' + esc(readRich(b.text)) + '</p>' +
          '<span class="chev">›</span></div>' + imageHtml(imgSrc(b), '', readRich(b.title)) + '</div>';
      }).join('');
    }
    if (w.type === 'roll' && blocks.length === 1) {
      return imageHtml(imgSrc(blocks[0]), 'w-img');
    }
    var cls = w.type === 'tileXL' ? 'grid-2' : (w.type === 'tileL' ? 'grid-3' : 'grid-4');
    return '<div class="w-grid ' + cls + '">' + blocks.map(function (b) {
      var title = readRich(b.title), text = readRich(b.text);
      return '<div class="w-card">' + imageHtml(imgSrc(b), '', title) +
        ((title || text) ? '<div class="card-body"><h4>' + esc(title) + '</h4><p>' + esc(text) + '</p></div>' : '') +
        '</div>';
    }).join('') + '</div>';
  }

  function textBlockHtml(w) {
    var size = (w.title && w.title.size) || 'size5';
    return '<div class="w-text ' + (size === 'size3' ? 'size-3' : (size === 'size7' ? 'size-7' : '')) + '">' +
      '<h3>' + esc(readRich(w.title)) + '</h3>' +
      '<div class="rich">' + richHtml(readRich(w.text)) + '</div></div>';
  }

  function tableHtml(w) {
    var rows = w.rows || [];
    if (!rows.length) return '<div class="video-empty">在右侧填写表格内容</div>';
    return '<div class="w-table"><table>' + rows.map(function (row, r) {
      var tag = w.header && r === 0 ? 'th' : 'td';
      return '<tr>' + (row.length ? row : ['']).map(function (cell) {
        return '<' + tag + '>' + esc(cell) + '</' + tag + '>';
      }).join('') + '</tr>';
    }).join('') + '</table></div>';
  }

  function listHtml(w) {
    var items = w.items || [];
    var theme = w.theme || 'bullet';
    var title = readRich(w.title);
    var head = title ? '<h4>' + esc(title) + '</h4>' : '';
    if (theme === 'image' && items.some(function (it) { return it && it.img && (it.img.src || typeof it.img === 'string'); })) {
      return '<div class="w-list image-list">' + head + items.map(function (item) {
        item = item && typeof item === 'object' ? item : { text: item };
        return '<div class="list-card">' + imageHtml(imgSrc(item), '', readRich(item.title)) +
          '<div class="list-copy"><strong>' + esc(readRich(item.title)) + '</strong><span>' + esc(readRich(item.text)) + '</span></div></div>';
      }).join('') + '</div>';
    }
    var tag = theme === 'number' ? 'ol' : 'ul';
    return '<div class="w-list">' + head + '<' + tag + '>' +
      items.map(function (item) {
        item = item && typeof item === 'object' ? item : { text: item };
        return '<li>' + (readRich(item.title) ? '<strong>' + esc(readRich(item.title)) + '</strong> ' : '') +
          esc(readRich(item.text)) + '</li>';
      }).join('') + '</' + tag + '></div>';
  }

  function videoHtml(w) {
    var url = w.url || '';
    if (!url) return '<div class="w-video"><div class="video-empty">在右侧填写视频链接</div></div>';
    if (/\.(mp4|webm|ogg)(\?|$)/i.test(url)) {
      return '<div class="w-video"><video src="' + esc(url) + '" controls></video></div>';
    }
    var embed = url;
    var yt = url.match(/(?:youtube\.com\/watch\?v=|youtu\.be\/)([\w-]+)/);
    if (yt) embed = 'https://www.youtube.com/embed/' + yt[1];
    var vk = url.match(/vk\.com\/video(-?\d+)_(\d+)/);
    if (vk) embed = 'https://vk.com/video_ext.php?oid=' + vk[1] + '&id=' + vk[2];
    return '<div class="w-video"><iframe src="' + esc(embed) + '" allowfullscreen loading="lazy"></iframe></div>';
  }

  function iconGridHtml(w) {
    return '<div class="icon-grid">' + (w.items || []).map(function (item) {
      return '<div class="icon-cell"><div class="ico">' +
        (item.icon ? '<img src="' + esc(item.icon) + '" alt="">' : esc((item.title || '•').slice(0, 1))) +
        '</div><strong>' + esc(item.title || '') + '</strong><span>' + esc(item.text || '') + '</span></div>';
    }).join('') + '</div>';
  }

  function widgetHtml(w, index) {
    var body = '';
    if (w.widgetName === 'raShowcase') body = showcaseHtml(w);
    else if (w.widgetName === 'raTextBlock') body = textBlockHtml(w);
    else if (w.widgetName === 'raTable') body = tableHtml(w);
    else if (w.widgetName === 'raList' || w.widgetName === 'list') body = listHtml(w);
    else if (w.widgetName === 'raVideo') body = videoHtml(w);
    else if (w.widgetName === 'raIconGrid') body = iconGridHtml(w);
    else body = '<div class="video-empty">未知模块：' + esc(w.widgetName || '') + '</div>';
    var tools = '<div class="w-tools">' +
      '<button type="button" data-waction="up" title="上移">' + icon('up') + '</button>' +
      '<button type="button" data-waction="down" title="下移">' + icon('down') + '</button>' +
      '<button type="button" data-waction="copy" title="复制">' + icon('copy') + '</button>' +
      '<button type="button" class="del" data-waction="del" title="删除">' + icon('trash') + '</button>' +
      '</div>';
    return '<div class="w-item' + (state.selected === index ? ' selected' : '') +
      (state.dropIndex === index ? ' drop-before' : '') + '" data-index="' + index + '">' +
      tools + body + '</div>';
  }

  function renderCanvas() {
    var canvas = $('#canvas');
    canvas.style.maxWidth = state.view === 'mobile' ? '390px' : 'none';
    canvas.style.margin = state.view === 'mobile' ? '0 auto' : '0';
    if (!state.content.length) {
      canvas.innerHTML = '<div class="canvas-empty"><div class="empty-icon">' + icon('layout') +
        '</div><strong>从左侧选择模块，或拖入图片开始</strong><span>支持图片、图文、图标、文本、列表、视频、表格</span></div>';
      return;
    }
    canvas.innerHTML = state.content.map(widgetHtml).join('') +
      (state.dropIndex === state.content.length ? '<div class="drop-line"></div>' : '');
  }

  function renderAll() {
    renderUsed();
    renderCanvas();
    renderProps();
  }

  function field(label, path, value, placeholder) {
    return '<div class="field"><label>' + esc(label) + '</label><input type="text" data-path="' +
      esc(path) + '" value="' + esc(value || '') + '" placeholder="' + esc(placeholder || '') + '"></div>';
  }
  function textarea(label, attr, value, hint) {
    return '<div class="field"><label>' + esc(label) + '</label><textarea ' + attr + '>' + esc(value || '') +
      '</textarea>' + (hint ? '<div class="hint">' + esc(hint) + '</div>' : '') + '</div>';
  }
  function selectField(label, path, value, options) {
    return '<div class="field"><label>' + esc(label) + '</label><select data-path="' + esc(path) + '">' +
      options.map(function (o) {
        return '<option value="' + esc(o[0]) + '"' + (String(o[0]) === String(value) ? ' selected' : '') + '>' + esc(o[1]) + '</option>';
      }).join('') + '</select></div>';
  }

  function blockEditor(block, index) {
    return '<div class="block-card">' +
      '<div class="block-card-head"><span>图片 ' + (index + 1) + '</span>' +
      '<button type="button" data-block-del="' + index + '">删除</button></div>' +
      '<div class="field"><label>图片 URL</label><div class="field-row">' +
      '<input type="text" data-path="blocks.' + index + '.img.src" value="' + esc(block.img && block.img.src || '') + '" placeholder="https://...">' +
      '<button class="btn" type="button" data-upload="' + index + '">上传</button></div></div>' +
      '<div class="field"><label>标题</label><input type="text" data-block-field="title" data-block="' + index +
      '" value="' + esc(readRich(block.title)) + '" placeholder="可选"></div>' +
      '<div class="field"><label>描述</label><textarea data-block-field="text" data-block="' + index +
      '" placeholder="可选">' + esc(readRich(block.text)) + '</textarea></div>' +
      '</div>';
  }

  function renderProps() {
    var props = $('#props');
    if (state.selected < 0 || !state.content[state.selected]) {
      props.innerHTML = '<div class="prop-empty">' + icon('layout') + '请在画布中选择一个组件</div>';
      return;
    }
    var w = state.content[state.selected];
    var meta = moduleMeta(w);
    var html = '<div class="prop-head"><span class="badge">' + esc(meta.name) + '</span><strong>模块 ' +
      (state.selected + 1) + '</strong><div class="prop-actions">' +
      '<button type="button" data-paction="up" title="上移">' + icon('up') + '</button>' +
      '<button type="button" data-paction="down" title="下移">' + icon('down') + '</button>' +
      '<button type="button" data-paction="copy" title="复制">' + icon('copy') + '</button>' +
      '<button type="button" data-paction="del" title="删除">' + icon('trash') + '</button>' +
      '</div></div>';

    if (w.widgetName === 'raShowcase') {
      html += selectField('布局', 'type', w.type, [
        ['roll', '图片（单图）'], ['billboard', '横幅图文'], ['chess', '左右图文'],
        ['tileXL', '双组图文'], ['tileL', '三组图文'], ['tileM', '四组图文'], ['tileSecondary', '图标图文']
      ]);
      html += '<div class="hint" style="margin:-6px 0 12px;color:#a2aab5;font-size:10.5px">' +
        esc(TYPE_HINTS[w.type] || '') + '</div>';
      html += (w.blocks || []).map(blockEditor).join('');
      html += '<button class="add-block" type="button" data-add-block="1">+ 添加一组图文</button>';
    } else if (w.widgetName === 'raTextBlock') {
      html += field('标题', '__title', readRich(w.title), '模块标题');
      html += textarea('正文', 'data-path="__text" rows="9"', readRich(w.text), '每行一条；以 • / - 开头会渲染为列表');
      html += '<div class="field-row">' +
        selectField('标题字号', '__titleSize', (w.title && w.title.size) || 'size5', [['size3', '小'], ['size5', '中'], ['size7', '大']]) +
        selectField('对齐', '__titleAlign', (w.title && w.title.align) || 'left', [['left', '左对齐'], ['center', '居中'], ['right', '右对齐']]) +
        '</div>';
    } else if (w.widgetName === 'raTable') {
      html += '<div class="check-row"><input type="checkbox" data-path="header"' + (w.header ? ' checked' : '') + '><label>首行作为表头</label></div>';
      html += textarea('表格内容', 'data-table="1" rows="9"',
        (w.rows || []).map(function (row) { return row.join(' | '); }).join('\n'),
        '每行一条，单元格用 | 分隔');
    } else if (w.widgetName === 'list' || w.widgetName === 'raList') {
      html += selectField('样式', 'theme', w.theme || 'bullet', [['bullet', '圆点'], ['number', '数字'], ['image', '图文']]);
      html += textarea('列表项', 'data-list="1" rows="8"',
        (w.items || []).map(function (it) {
          if (typeof it === 'string') return it;
          var title = readRich(it.title), text = readRich(it.text);
          return title ? title + ' | ' + text : text;
        }).join('\n'),
        '每行一条；可用「标题 | 正文」');
    } else if (w.widgetName === 'raVideo') {
      html += field('视频链接', 'url', w.url, 'YouTube / VK / mp4 直链');
      html += selectField('类型', 'videoType', w.videoType || 'auto', [['auto', '自动识别'], ['youtube', 'YouTube'], ['embedded', '嵌入播放']]);
    } else if (w.widgetName === 'raIconGrid') {
      html += textarea('图标项', 'data-icons="1" rows="8"',
        (w.items || []).map(function (it) { return [it.icon || '', it.title || '', it.text || ''].join(' | '); }).join('\n'),
        '每行一条：图标URL | 标题 | 说明');
    }
    props.innerHTML = html;
  }

  function setByPath(target, path, value) {
    var parts = path.split('.').map(function (p) { return /^\d+$/.test(p) ? Number(p) : p; });
    var cursor = target;
    for (var i = 0; i < parts.length - 1; i += 1) {
      var key = parts[i];
      if (cursor[key] == null) cursor[key] = typeof parts[i + 1] === 'number' ? [] : {};
      cursor = cursor[key];
    }
    cursor[parts[parts.length - 1]] = value;
  }

  function addWidget(kind, index) {
    snapshot();
    var w = createWidget(kind);
    if (index == null || index < 0 || index > state.content.length) state.content.push(w);
    else state.content.splice(index, 0, w);
    state.selected = index == null ? state.content.length - 1 : index;
    state.dropIndex = -1;
    renderAll();
    var item = $('.w-item[data-index="' + state.selected + '"]');
    if (item && item.scrollIntoView) item.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  function removeWidget(index) {
    if (!state.content[index]) return;
    snapshot();
    state.content.splice(index, 1);
    if (!state.content.length) state.selected = -1;
    else state.selected = Math.min(index, state.content.length - 1);
    renderAll();
  }

  function moveWidget(from, to) {
    if (from < 0 || from >= state.content.length || to < 0 || to > state.content.length) return;
    var insertAt = to > from ? to - 1 : to;
    if (insertAt === from) return;
    snapshot();
    var item = state.content.splice(from, 1)[0];
    state.content.splice(insertAt, 0, item);
    state.selected = insertAt;
    renderAll();
  }

  function duplicateWidget(index) {
    if (!state.content[index]) return;
    snapshot();
    var copy = clone(state.content[index]);
    state.content.splice(index + 1, 0, copy);
    state.selected = index + 1;
    renderAll();
  }

  function selectWidget(index) {
    state.selected = index;
    renderAll();
  }

  function clearCanvas() {
    if (!state.content.length) return;
    if (!window.confirm('确定清空画布中的全部模块？')) return;
    snapshot();
    state.content = [];
    state.selected = -1;
    renderAll();
    toast('已清空画布');
  }

  function openModal(id) { $('#' + id).classList.add('show'); }
  function closeModal(id) { $('#' + id).classList.remove('show'); }

  function uploadFiles(files, target) {
    if (!files || !files.length) return Promise.resolve([]);
    var form = new FormData();
    Array.prototype.forEach.call(files, function (file) { form.append('files', file); });
    setStatus('正在上传 ' + files.length + ' 张图片...');
    return fetch(API + '/upload', { method: 'POST', body: form })
      .then(function (res) {
        return res.json().then(function (data) {
          if (!res.ok) throw new Error(data.detail || '上传失败');
          return data.urls || [];
        });
      })
      .then(function (urls) {
        applyUploadedImages(urls, target);
        setStatus('已上传 ' + urls.length + ' 张图片');
        toast('图片已上传');
        return urls;
      })
      .catch(function (err) {
        setStatus(err.message || '上传失败', true);
        toast(err.message || '上传失败', true);
        return [];
      });
  }

  function applyUploadedImages(urls, target) {
    if (!urls.length) return;
    snapshot();
    if (target && target.kind === 'block') {
      var w = state.content[target.index];
      if (w && w.blocks) w.blocks[target.block].img = { src: urls[0] };
    } else if (target && target.kind === 'widget') {
      var w2 = state.content[target.index];
      if (w2 && w2.blocks) {
        while (w2.blocks.length < urls.length) w2.blocks.push({ img: { src: '' }, title: richNode(''), text: richNode('') });
        urls.forEach(function (url, i) { w2.blocks[i].img = { src: url }; });
      }
    } else if (target && target.kind === 'smart') {
      var w3 = state.content[target.index];
      if (w3 && w3.widgetName === 'raShowcase') {
        w3.blocks = w3.blocks || [];
        urls.forEach(function (url) { w3.blocks.push({ img: { src: url }, title: richNode(''), text: richNode('') }); });
      } else {
        var created = createWidget('roll');
        created.blocks = urls.map(function (url) { return { img: { src: url }, title: richNode(''), text: richNode('') }; });
        state.content.push(created);
        state.selected = state.content.length - 1;
      }
    } else {
      var created2 = createWidget('roll');
      created2.blocks = urls.map(function (url) { return { img: { src: url }, title: richNode(''), text: richNode('') }; });
      state.content.push(created2);
      state.selected = state.content.length - 1;
    }
    renderAll();
  }

  var pendingUpload = null;
  function pickImages(target) {
    pendingUpload = target || null;
    $('#filePicker').value = '';
    $('#filePicker').click();
  }

  function gatherImages() {
    var urls = [];
    state.content.forEach(function (w) {
      if (w.widgetName === 'raShowcase') {
        (w.blocks || []).forEach(function (b) {
          var src = imgSrc(b);
          if (src && src.indexOf('data:') !== 0 && urls.indexOf(src) < 0) urls.push(src);
        });
      } else if (w.widgetName === 'raIconGrid') {
        (w.items || []).forEach(function (it) { if (it.icon) urls.push(it.icon); });
      }
    });
    return urls.slice(0, 12);
  }

  function appendAiContent(content) {
    var normalized = normalizeDocument({ content: content, version: state.version });
    if (!normalized.content.length) return 0;
    snapshot();
    normalized.content.forEach(function (w) { state.content.push(w); });
    state.selected = state.content.length - normalized.content.length;
    renderAll();
    return normalized.content.length;
  }

  function runAi() {
    var title = $('#aiTitle').value.trim();
    var description = $('#aiDesc').value.trim();
    if (!title && !description) { toast('请先填写商品标题或描述', true); return; }
    var btn = $('#aiRun');
    btn.disabled = true;
    btn.textContent = '生成中...';
    setStatus('AI 正在生成富内容...');
    fetch(API + '/ai/generate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: title, description: description,
        attributes: state.product.attributes || {},
        language: $('#aiLang').value,
        imageUrls: gatherImages()
      })
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw new Error(data.detail || '生成失败');
        return data;
      });
    }).then(function (data) {
      var count = appendAiContent(data.content || []);
      closeModal('aiModal');
      setStatus('AI 已生成 ' + count + ' 个模块');
      toast(count ? '已追加 ' + count + ' 个 AI 模块' : 'AI 没有返回可用模块', !count);
    }).catch(function (err) {
      setStatus(err.message || '生成失败', true);
      toast(err.message || '生成失败', true);
    }).finally(function () {
      btn.disabled = false;
      btn.textContent = '开始生成';
    });
  }

  function translateAll() {
    if (!state.content.length) { toast('画布为空', true); return; }
    var lang = $('#translateLang').value;
    var btn = $('#btnTranslate');
    btn.disabled = true;
    setStatus('正在翻译...');
    fetch(API + '/ai/translate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: documentPayload(), language: lang })
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw new Error(data.detail || '翻译失败');
        return data;
      });
    }).then(function (data) {
      var doc = normalizeDocument(data.content || data);
      if (!doc.content.length) throw new Error('翻译结果为空');
      snapshot();
      state.content = doc.content;
      state.selected = Math.min(state.selected, state.content.length - 1);
      renderAll();
      setStatus('翻译完成');
      toast('已翻译为 ' + lang.toUpperCase());
    }).catch(function (err) {
      setStatus(err.message || '翻译失败', true);
      toast(err.message || '翻译失败', true);
    }).finally(function () { btn.disabled = false; });
  }

  function loadTemplates() {
    var list = $('#tplList');
    list.innerHTML = '<div class="tpl-empty">加载中...</div>';
    fetch(API + '/templates').then(function (res) { return res.json(); }).then(function (data) {
      var items = data.list || [];
      if (!items.length) { list.innerHTML = '<div class="tpl-empty">还没有模板，保存当前画布即可创建。</div>'; return; }
      list.innerHTML = items.map(function (t) {
        return '<div class="tpl-item" data-tpl="' + t.id + '">' +
          '<span class="t-ico">' + icon('layout') + '</span>' +
          '<span class="t-main"><strong>' + esc(t.name) + '</strong><span>' + (t.widgetCount || 0) + ' 个模块</span></span>' +
          '<button class="t-del" type="button" data-tpl-del="' + t.id + '" title="删除">' + icon('trash') + '</button>' +
          '</div>';
      }).join('');
    }).catch(function () { list.innerHTML = '<div class="tpl-empty">模板加载失败</div>'; });
  }

  function saveTemplate() {
    var name = $('#tplName').value.trim();
    if (!name) { toast('请输入模板名称', true); return; }
    fetch(API + '/templates', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name, content: documentPayload() })
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw new Error(data.detail || '保存失败');
        return data;
      });
    }).then(function () {
      $('#tplName').value = '';
      loadTemplates();
      toast('模板已保存');
    }).catch(function (err) { toast(err.message || '保存失败', true); });
  }

  function useTemplate(id) {
    fetch(API + '/templates/' + id).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw new Error(data.detail || '读取失败');
        return data;
      });
    }).then(function (data) {
      var doc = normalizeDocument(data.template && data.template.content || data);
      snapshot();
      state.content = doc.content;
      state.version = doc.version;
      state.selected = state.content.length ? 0 : -1;
      renderAll();
      closeModal('tplModal');
      toast('已套用模板');
    }).catch(function (err) { toast(err.message || '套用失败', true); });
  }

  function deleteTemplate(id) {
    fetch(API + '/templates/' + id, { method: 'DELETE' }).then(function () {
      loadTemplates();
      toast('模板已删除');
    }).catch(function () { toast('删除失败', true); });
  }

  function saveToField() {
    if (state.selected >= 0) { /* keep selection */ }
    var json = JSON.stringify(documentPayload());
    postMessage({ type: 'JSON_RESULT', json: json });
    setStatus('已保存到字段');
    toast('已保存到商品字段');
  }

  function copyJson() {
    var text = JSON.stringify(documentPayload(), null, 2);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { toast('JSON 已复制'); }).catch(function () { fallbackCopy(text); });
    } else fallbackCopy(text);
  }
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast('JSON 已复制'); } catch (e) { toast('复制失败', true); }
    document.body.removeChild(ta);
  }

  function exportJson() {
    var blob = new Blob([JSON.stringify(documentPayload(), null, 2)], { type: 'application/json;charset=utf-8' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'rich-content-' + Date.now() + '.json';
    document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 400);
    toast('JSON 已导出');
  }

  function importJson(text) {
    try {
      var doc = normalizeDocument(text);
      snapshot();
      state.content = doc.content;
      state.version = doc.version;
      state.selected = state.content.length ? 0 : -1;
      renderAll();
      closeModal('importModal');
      toast('已导入 ' + state.content.length + ' 个模块');
    } catch (err) {
      toast('JSON 无效：' + err.message, true);
    }
  }

  function postMessage(payload) {
    try { window.parent.postMessage(payload, '*'); } catch (e) { /* ignore */ }
  }

  function bind() {
    $('#moduleList').addEventListener('click', function (e) {
      var add = e.target.closest('[data-add]');
      if (add) { e.stopPropagation(); addWidget(add.getAttribute('data-add')); return; }
      var module = e.target.closest('.module');
      if (module) addWidget(module.getAttribute('data-kind'));
    });

    $('#canvas').addEventListener('click', function (e) {
      var action = e.target.closest('[data-waction]');
      if (action) {
        e.stopPropagation();
        var index = Number(action.closest('.w-item').getAttribute('data-index'));
        var name = action.getAttribute('data-waction');
        if (name === 'up') moveWidget(index, index - 1);
        else if (name === 'down') moveWidget(index, index + 1);
        else if (name === 'copy') duplicateWidget(index);
        else if (name === 'del') removeWidget(index);
        return;
      }
      var item = e.target.closest('.w-item');
      if (item) selectWidget(Number(item.getAttribute('data-index')));
    });

    $('#props').addEventListener('click', function (e) {
      var action = e.target.closest('[data-paction]');
      if (action) {
        var name = action.getAttribute('data-paction');
        if (name === 'up') moveWidget(state.selected, state.selected - 1);
        else if (name === 'down') moveWidget(state.selected, state.selected + 1);
        else if (name === 'copy') duplicateWidget(state.selected);
        else if (name === 'del') removeWidget(state.selected);
        return;
      }
      var upload = e.target.closest('[data-upload]');
      if (upload) {
        pickImages({ kind: 'block', index: state.selected, block: Number(upload.getAttribute('data-upload')) });
        return;
      }
      var delBlock = e.target.closest('[data-block-del]');
      if (delBlock) {
        var w = state.content[state.selected];
        if (!w || !w.blocks) return;
        snapshot();
        w.blocks.splice(Number(delBlock.getAttribute('data-block-del')), 1);
        if (!w.blocks.length) w.blocks.push({ img: { src: '' }, title: richNode(''), text: richNode('') });
        renderAll();
        return;
      }
      var addBlock = e.target.closest('[data-add-block]');
      if (addBlock) {
        var w2 = state.content[state.selected];
        if (w2 && w2.blocks) {
          snapshot();
          w2.blocks.push({ img: { src: '' }, title: richNode(''), text: richNode('') });
          renderAll();
        }
      }
    });

    $('#props').addEventListener('input', function (e) {
      var el = e.target.closest('[data-path], [data-block-field], [data-table], [data-list], [data-icons]');
      if (!el || state.selected < 0) return;
      var w = state.content[state.selected];
      if (!w) return;
      var value = el.type === 'checkbox' ? el.checked : el.value;
      if (el.hasAttribute('data-block-field')) {
        var block = w.blocks[Number(el.getAttribute('data-block'))];
        if (!block) return;
        var fieldName = el.getAttribute('data-block-field');
        block[fieldName] = richNode(value);
      } else if (el.hasAttribute('data-table')) {
        w.rows = String(value).split(/\r?\n/).map(function (line) { return line.split('|').map(function (c) { return c.trim(); }); });
      } else if (el.hasAttribute('data-list')) {
        var previousItems = w.items || [];
        w.items = String(value).split(/\r?\n/).filter(function (line) { return line.trim() !== ''; }).map(function (line, index) {
          var parts = line.split('|');
          var old = previousItems[index];
          return {
            title: parts.length > 1 ? parts.shift().trim() : '',
            text: parts.join('|').trim(),
            img: old && old.img ? old.img : null
          };
        });
      } else if (el.hasAttribute('data-icons')) {
        w.items = String(value).split(/\r?\n/).filter(function (line) { return line.trim() !== ''; }).map(function (line) {
          var parts = line.split('|').map(function (p) { return p.trim(); });
          return { icon: parts[0] || '', title: parts[1] || '', text: parts.slice(2).join(' | ') || '' };
        });
      } else {
        var path = el.getAttribute('data-path');
        if (path === '__title') {
          var size = (w.title && w.title.size) || 'size5';
          var align = (w.title && w.title.align) || 'left';
          if (w.widgetName === 'raTextBlock' || w.widgetName === 'raList') w.title = richNode(value, size, align);
          else {
            if (!w.title || typeof w.title !== 'object') w.title = richNode(value);
            else setByPath(w.title, 'items.0.content', value);
          }
        } else if (path === '__text') {
          var s = (w.text && w.text.size) || 'size2';
          var a = (w.text && w.text.align) || 'left';
          w.text = richNode(value, s, a);
        } else if (path === '__titleSize' || path === '__titleAlign') {
          var key = path === '__titleSize' ? 'size' : 'align';
          if (w.title && typeof w.title === 'object') w.title[key] = value;
        } else {
          setByPath(w, path, value);
        }
      }
      renderUsed();
      renderCanvas();
      setStatus('未保存');
    });

    $('#props').addEventListener('change', function (e) {
      if (e.target.matches('select[data-path="type"], select[data-path="__titleSize"], select[data-path="__titleAlign"]')) {
        renderCanvas();
        if (e.target.getAttribute('data-path') === 'type') renderProps();
      }
    });

    $('#viewSeg').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-view]');
      if (!btn) return;
      state.view = btn.getAttribute('data-view');
      $$('#viewSeg button').forEach(function (b) { b.classList.toggle('active', b === btn); });
      renderCanvas();
    });

    $('#usedList').addEventListener('click', function (e) {
      var copy = e.target.closest('[data-used-copy]');
      if (copy) { duplicateWidget(Number(copy.getAttribute('data-used-copy'))); return; }
      var del = e.target.closest('[data-used-del]');
      if (del) { removeWidget(Number(del.getAttribute('data-used-del'))); return; }
      var row = e.target.closest('[data-used]');
      if (row) selectWidget(Number(row.getAttribute('data-used')));
    });

    // drag from module list
    $('#moduleList').addEventListener('dragstart', function (e) {
      var m = e.target.closest('.module');
      if (!m) return;
      e.dataTransfer.setData('text/bcs-module', m.getAttribute('data-kind'));
      e.dataTransfer.setData('text/plain', m.getAttribute('data-kind'));
      e.dataTransfer.effectAllowed = 'copy';
    });
    // drag existing modules
    $('#usedList').addEventListener('dragstart', function (e) {
      var row = e.target.closest('[data-used]');
      if (!row) return;
      e.dataTransfer.setData('text/bcs-used', row.getAttribute('data-used'));
      e.dataTransfer.effectAllowed = 'move';
      row.classList.add('dragging');
    });
    $('#usedList').addEventListener('dragend', function (e) {
      var row = e.target.closest('[data-used]');
      if (row) row.classList.remove('dragging');
    });
    $('#usedList').addEventListener('dragover', function (e) {
      if (e.target.closest('[data-used]')) e.preventDefault();
    });
    $('#usedList').addEventListener('drop', function (e) {
      var target = e.target.closest('[data-used]');
      var from = e.dataTransfer.getData('text/bcs-used');
      if (!target || from === '') return;
      e.preventDefault();
      moveWidget(Number(from), Number(target.getAttribute('data-used')));
    });

    var canvas = $('#canvas');
    canvas.addEventListener('dragover', function (e) {
      e.preventDefault();
      var items = $$('.w-item', canvas);
      var index = items.length;
      for (var i = 0; i < items.length; i += 1) {
        var rect = items[i].getBoundingClientRect();
        if (e.clientY < rect.top + rect.height / 2) { index = i; break; }
      }
      state.dropIndex = index;
      $$('.drop-before', canvas).forEach(function (el) { el.classList.remove('drop-before'); });
      if (index < items.length) items[index].classList.add('drop-before');
      else {
        var line = $('.drop-line', canvas);
        if (!line) { line = document.createElement('div'); line.className = 'drop-line'; canvas.appendChild(line); }
      }
    });
    canvas.addEventListener('dragleave', function (e) {
      if (e.target === canvas) {
        state.dropIndex = -1;
        $$('.drop-before', canvas).forEach(function (el) { el.classList.remove('drop-before'); });
        var line = $('.drop-line', canvas);
        if (line) line.remove();
      }
    });
    canvas.addEventListener('drop', function (e) {
      e.preventDefault();
      var kind = e.dataTransfer.getData('text/bcs-module');
      var used = e.dataTransfer.getData('text/bcs-used');
      var index = state.dropIndex;
      state.dropIndex = -1;
      if (kind) addWidget(kind, index);
      else if (used !== '') moveWidget(Number(used), index > Number(used) ? index - 1 : index);
    });

    $('#filePicker').addEventListener('change', function (e) {
      uploadFiles(e.target.files, pendingUpload);
      pendingUpload = null;
    });
    $('#jsonPicker').addEventListener('change', function (e) {
      var file = e.target.files && e.target.files[0];
      if (!file) return;
      var reader = new FileReader();
      reader.onload = function () { importJson(String(reader.result || '')); };
      reader.readAsText(file, 'utf-8');
    });

    $('#btnSave').addEventListener('click', saveToField);
    $('#btnCopy').addEventListener('click', copyJson);
    $('#btnExport').addEventListener('click', exportJson);
    $('#btnClear').addEventListener('click', clearCanvas);
    $('#btnTranslate').addEventListener('click', translateAll);
    $('#btnSmartImages').addEventListener('click', function () {
      pickImages({ kind: 'smart', index: state.selected });
    });
    $('#btnAi').addEventListener('click', function () {
      if (!$('#aiTitle').value) $('#aiTitle').value = state.product.title || '';
      if (!$('#aiDesc').value) $('#aiDesc').value = state.product.description || '';
      openModal('aiModal');
    });
    $('#aiRun').addEventListener('click', runAi);
    $('#btnTemplates').addEventListener('click', function () { openModal('tplModal'); loadTemplates(); });
    $('#tplSave').addEventListener('click', saveTemplate);
    $('#tplList').addEventListener('click', function (e) {
      var del = e.target.closest('[data-tpl-del]');
      if (del) { e.stopPropagation(); deleteTemplate(del.getAttribute('data-tpl-del')); return; }
      var item = e.target.closest('[data-tpl]');
      if (item) useTemplate(item.getAttribute('data-tpl'));
    });
    $('#btnImport').addEventListener('click', function () {
      $('#importText').value = '';
      openModal('importModal');
      setTimeout(function () { $('#importText').focus(); }, 50);
    });
    $('#importRun').addEventListener('click', function () { importJson($('#importText').value); });
    $('#importText').addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') importJson(e.target.value);
    });

    $$('[data-close]').forEach(function (btn) {
      btn.addEventListener('click', function () { closeModal(btn.getAttribute('data-close')); });
    });
    $$('.overlay').forEach(function (overlay) {
      overlay.addEventListener('mousedown', function (e) { if (e.target === overlay) overlay.classList.remove('show'); });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') $$('.overlay.show').forEach(function (o) { o.classList.remove('show'); });
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); undo(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); saveToField(); }
    });

    window.addEventListener('message', function (event) {
      var data = event.data || {};
      if (data.type === 'LOAD_JSON') {
        try {
          var doc = normalizeDocument(data.json);
          state.content = doc.content;
          state.version = doc.version;
          state.selected = state.content.length ? 0 : -1;
          renderAll();
          postMessage({ type: 'LOAD_RESULT', success: true, count: state.content.length });
        } catch (err) {
          postMessage({ type: 'LOAD_RESULT', success: false, error: err.message });
        }
      } else if (data.type === 'PRODUCT_CONTEXT') {
        state.product = data.product || state.product;
      } else if (data.type === 'INSERT_IMAGES' && Array.isArray(data.urls)) {
        applyUploadedImages(data.urls, { kind: 'smart', index: state.selected });
      } else if (data.type === 'GET_JSON') {
        postMessage({ type: 'JSON_RESULT', requestId: data.requestId, json: JSON.stringify(documentPayload()) });
      } else if (data.type === 'PING') {
        postMessage({ type: 'PONG' });
      }
    });
  }

  function init() {
    bind();
    renderModuleList();
    var demo = /(?:\?|&)demo=1(?:&|$)/.test(window.location.search);
    if (demo) {
      state.content = demoDocument().content;
      state.selected = 0;
    }
    renderAll();
    postMessage({ type: 'EDITOR_READY' });
  }

  window.BCSEditor = {
    getDocument: function () { return documentPayload(); },
    setDocument: function (doc) {
      var normalized = normalizeDocument(doc);
      state.content = normalized.content;
      state.version = normalized.version;
      state.selected = state.content.length ? 0 : -1;
      renderAll();
      return state.content.length;
    },
    addWidget: addWidget
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
