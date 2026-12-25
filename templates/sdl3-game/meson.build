project('playos-template-sdl3-game', 'c',
  version: '1.0.0',
  license: 'MIT',
  default_options: ['c_std=c99', 'warning_level=2', 'buildtype=release'])

playos_sdl_dep = dependency('playos-sdl', version: '>=0.1.0')
sdl3_dep = dependency('sdl3', version: '>=3.2.0')
playos_dep = dependency('playos')

cc = meson.get_compiler('c')
m_dep = cc.find_library('m', required: false)

executable('game', 'src/main.c',
  dependencies: [playos_sdl_dep, sdl3_dep, playos_dep, m_dep],
  install: false)
