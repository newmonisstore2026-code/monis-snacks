import {getDocument, GlobalWorkerOptions} from './pdf.min.mjs';

GlobalWorkerOptions.workerSrc = new URL('./pdf.worker.min.mjs', import.meta.url).href;

function columns(items) {
  const rows = [];
  for (const item of items) {
    if (!item.str?.trim()) continue;
    const [,,,,x,y] = item.transform;
    let row = rows.find(row => Math.abs(row.y - y) <= 2);
    if (!row) rows.push(row = {y, cells:[]});
    row.cells.push({x,end:x + item.width,text:item.str});
  }
  return rows.sort((a,b) => b.y-a.y).map(row => {
    const joined = [];
    for (const cell of row.cells.sort((a,b) => a.x-b.x)) {
      const previous = joined.at(-1);
      if (previous && cell.x - previous.end < 28) {
        const gap = cell.x - previous.end;
        previous.text += (gap > 2 && !previous.text.endsWith(' ') ? ' ' : '') + cell.text;
        previous.end = cell.end;
      } else joined.push({...cell});
    }
    return joined.map(cell => ({x:cell.x,text:cell.text.trim().replace(/\s+/g,' ')}));
  });
}

const unitAliases = {
  g:'g',gr:'g',grams:'g','ග්‍රෑම්':'g',kg:'kg',kgs:'kg','කිලෝ':'kg',
  pack:'packs',packs:'packs',packet:'packs',packets:'packs','පැකට්':'packs',
  pc:'pcs',pcs:'pcs',pieces:'pcs','ගණන':'pcs','කෑලි':'pcs',
  ml:'ml',l:'l',litre:'l',litres:'l',liter:'l',liters:'l',
  tin:'tin',tins:'tin','ටින්':'tin'
};

function ingredientValue(name, text, source) {
  if (/^(?:to taste|රස අනුව)$/iu.test(text)) return {name,amount:null,unit:'රස අනුව',source};
  const match = /^(\d+(?:[.,]\d+)?)\s*(.*)$/u.exec(text);
  if (!match || Number(match[1].replace(',','.')) <= 0) return null;
  const rawUnit = match[2].trim().toLowerCase();
  const defaultUnit = /^(?:බිත්තර|eggs?)$/iu.test(name) ? 'pcs' :
    /^(?:සැමන්|salmon)$/iu.test(name) ? 'tin' : '';
  const unit = Object.hasOwn(unitAliases, rawUnit) ? unitAliases[rawUnit] : (!rawUnit ? defaultUnit : '');
  const damaged = name.includes('\u0000');
  return {name:name.replaceAll('\u0000','').trim(),amount:Number(match[1].replace(',','.')),unit,source,damaged};
}

function parseRecipe(pages) {
  const common = {name:'',base:null,lines:[]};
  const variants = new Map();
  let source = '';
  let productNext = false;
  let sectionColumns = [];
  let inTable = false;
  let rowsNeedingReview = false;
  for (const cells of pages.flat()) {
    const line = cells.map(cell => cell.text).join(' ');
    if (/\bsignatures?\b|^අත්සන්/iu.test(line)) break;
    if (/selected recipe/iu.test(line)) {
      productNext = true;
      continue;
    }
    if (productNext) {
      common.name = line.slice(0,60);
      productNext = false;
      continue;
    }
    const title = /^(?:recipe(?: name)?|product(?: name)?|වට්ටෝරුව|කෑමේ නම)\s*[:：–-]\s*(.+)$/iu.exec(line);
    if (title) {
      common.name = title[1].slice(0,60);
      continue;
    }
    const base = /(?:base yield|batch quantity|yield|servings?|කෑලි)\s*[:：–-]?\s*(\d+)|\b(\d+)\s*(?:pcs|pieces)\b/iu.exec(line);
    if (base && !inTable && !common.base) common.base = Number(base[1] || base[2]);
    if (/(?:^|\/\s*)(?:upper bakery|bakery|උඩ බේකරියෙන්)\s*:?$/iu.test(line) ||
        /(?:^|\/\s*)(?:main stores|stores|ප්‍රධාන ගබඩාවෙන්)\s*:?$/iu.test(line)) {
      source = /bakery|බේකරි/iu.test(line) ? 'bakery' : 'store';
      inTable = true;
      sectionColumns = [];
      continue;
    }
    const looksLikeVariants = cells.length >= 3 &&
      cells.slice(1).every(cell => /^[^\d]+?\s+\d+\s*(?:pcs)?$/iu.test(cell.text));
    if (/^(?:ingredients?\b|අමුද්‍රව්‍ය)|\/\s*ingredients?$/iu.test(cells[0].text) || looksLikeVariants) {
      inTable = true;
      sectionColumns = [];
      if (cells.length >= 3) {
        for (const cell of cells.slice(1)) {
          const variant = /^([^\d]+?)\s+(\d+)\s*(?:pcs)?$/iu.exec(cell.text);
          if (!variant) continue;
          const [,label,yieldText] = variant;
          if (!variants.has(label)) variants.set(label,{name:label,base:Number(yieldText),lines:[]});
          sectionColumns.push({x:cell.x,recipe:variants.get(label)});
        }
      }
      continue;
    }
    if (sectionColumns.length >= 2 && cells.length >= 2) {
      const name = cells[0].text;
      for (const cell of cells.slice(1)) {
        if (/^[-–—]+$/u.test(cell.text)) continue;
        const nearest = sectionColumns.reduce((best,current) =>
          Math.abs(current.x-cell.x) < Math.abs(best.x-cell.x) ? current : best);
        const value = ingredientValue(name,cell.text,source);
        if (value) nearest.recipe.lines.push(value);
        else rowsNeedingReview = true;
      }
      continue;
    }
    let name = cells[0].text;
    let rawAmount = cells[1]?.text || '';
    if (cells.length === 1 && (inTable || source)) {
      const entry = /^(.+?)(?:\s*[:|]\s*|\s+)(\d+(?:[.,]\d+)?\s*(?:[\p{L}\p{M}]+)?|to taste|රස අනුව)$/iu.exec(name);
      if (entry) [,name,rawAmount] = entry;
    }
    const value = rawAmount && ingredientValue(name,rawAmount,source);
    if (value && !/^(?:batch|production|expiry|isbn)/iu.test(name)) common.lines.push(value);
    else if (inTable && rawAmount && !/required|issued|ප්‍රමාණය|අවශ්‍ය/iu.test(line)) rowsNeedingReview = true;
  }
  const choices = [...variants.values()].filter(recipe => recipe.lines.length);
  if (choices.length) return {choices, review:true};
  return {choices:common.lines.length ? [common] : [],
    review:rowsNeedingReview || common.lines.some(line => line.damaged)};
}

export async function extractRecipePdf(data) {
  const task = getDocument({data, isEvalSupported:false, useWasm:false, disableFontFace:true, useSystemFonts:false});
  try {
    const doc = await task.promise;
    if (doc.numPages > 20) throw new Error('page-limit');
    const pages = [];
    for (let page = 1; page <= doc.numPages; page++) {
      const contents = await (await doc.getPage(page)).getTextContent();
      pages.push(columns(contents.items));
    }
    return parseRecipe(pages);
  } finally {
    await task.destroy();
  }
}
