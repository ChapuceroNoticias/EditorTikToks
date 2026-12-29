"""Sube a GitHub la versión de esta PC. Las demás se actualizan al abrir el editor."""
import os, shutil, subprocess, sys
import actualizar as A

URL = os.environ.get('EDITOR_GIT') or f'https://github.com/{A.REPO}.git'


def git(*a, falla=True, muestra=False):
    r = subprocess.run(['git', *a], cwd=A.AQUI, text=True, encoding='utf8', errors='replace',
                       stdout=None if muestra else subprocess.PIPE, stderr=None if muestra else subprocess.STDOUT)
    if r.returncode and falla:
        raise SystemExit(f'\n  No se pudo: git {a[0]}\n{(r.stdout or "").strip()}')
    return r.returncode, (r.stdout or '').strip()


def main():
    if not shutil.which('git'):
        raise SystemExit('  Falta Git. Instálalo desde https://git-scm.com/download/win (todo «Siguiente») y vuelve a intentar.')
    if not os.path.isdir(os.path.join(A.AQUI, '.git')):
        git('init', '-q')
        git('remote', 'add', 'origin', URL)
    git('config', 'core.autocrlf', 'false')
    for k, v in (('user.name', 'ChapuceroNoticias'), ('user.email', 'ChapuceroNoticias@users.noreply.github.com')):
        if git('config', k, falla=False)[0]:
            git('config', k, v)
    if git('ls-remote', '--heads', 'origin', 'main')[1]:
        git('fetch', '-q', 'origin', 'main')
        remota = git('show', 'FETCH_HEAD:version.txt', falla=False)[1]
        if A.num(remota) > A.num(A.local()):
            raise SystemExit(f'  En GitHub hay una versión más nueva ({remota}) que la de esta PC ({A.local()}).\n'
                             '  Abre iniciar.bat para actualizarte y después publica.')
        git('symbolic-ref', 'HEAD', 'refs/heads/main')
        git('reset', '-q', 'FETCH_HEAD')                           # solo la historia: no cambia tus archivos
    else:
        remota = ''
        git('symbolic-ref', 'HEAD', 'refs/heads/main')
    git('add', '-A')
    if not git('diff', '--cached', '--name-only', falla=False)[1]:
        print(f'  No hay cambios que publicar (versión {A.local()}).')
        return
    v = A.local()
    if A.num(remota) == A.num(v):                                  # misma versión con cambios: sube el número
        n = list(A.num(v))
        v = '.'.join(map(str, n[:-1] + [n[-1] + 1]))
    print('  Cambios:\n' + git('diff', '--cached', '--stat')[1])
    if '--si' not in sys.argv and input(f'\n  ¿Publicar la versión {v} para todas las PC? (s/n) ').strip().lower() not in ('s', 'si', 'sí'):
        git('reset', '-q', falla=False)
        return
    with open(os.path.join(A.AQUI, 'version.txt'), 'w', encoding='utf8') as f:
        f.write(v + '\n')
    git('add', '-A')
    git('commit', '-q', '-m', f'Versión {v}')
    git('push', 'origin', 'main', muestra=True)
    print(f'\n  Publicada la versión {v}. Las demás PC la toman al abrir el editor (puede tardar unos 5 minutos en verse).')


if __name__ == '__main__':
    main()
