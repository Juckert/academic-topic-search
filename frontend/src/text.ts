const stopWords = new Set("и или а но в во на по у из за к ко о об от для до при с со без под над между через как".split(" "));
const endings = /(?:иями|ями|ами|иях|иям|ием|ией|ого|его|ому|ему|ыми|ими|ый|ий|ой|ая|яя|ое|ее|ые|ие|ую|юю|ых|их|ым|им|ом|ем|ам|ям|ах|ях|ов|ев|ей|ию|ия|ии|ью|ья|[аяоеуюыиьй])$/u;

export function normalize(text: string): string {
  return text.normalize("NFKC").toLocaleLowerCase("ru").replaceAll("ё", "е");
}

export function terms(text: string): Set<string> {
  return new Set((normalize(text).match(/[\p{L}\p{N}]+/gu) ?? []).filter((word) => !stopWords.has(word)));
}

/** A rough word base: «моделей» and «модель» become the same. Good enough for highlighting, not for search. */
export function wordBase(word: string): string {
  const value = normalize(word);
  const base = value.replace(endings, "");
  return value.length > 4 && base.length >= 3 ? base : value;
}

export function commonWords(left: string, right: string): Set<string> {
  const known = new Set([...terms(left)].map(wordBase));
  return new Set([...terms(right)].map(wordBase).filter((word) => known.has(word)));
}
