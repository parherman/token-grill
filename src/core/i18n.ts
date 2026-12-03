export interface Translator {
    _: (text: string) => string;
    ngettext: (singular: string, plural: string, count: number) => string;
}

export function formatText(template: string, ...values: Array<string | number>): string {
    let index = 0;
    return template.replace(/%[sd%]/g, token => {
        if (token === '%%')
            return '%';
        return String(values[index++] ?? '');
    });
}
