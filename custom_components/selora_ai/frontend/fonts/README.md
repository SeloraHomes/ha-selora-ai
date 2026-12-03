# Bundled fonts

The Selora panel and the dashboards that recipes install use these fonts. They
are bundled so that neither calls Google, and both keep their look when the home
is offline. The integration serves this folder at `/api/selora_ai/fonts/`
(`fonts.py`).

- **The panel** uses Inter and adds `fonts.css` to the page.
- **A recipe's dashboard** lists the fonts it needs in `dashboard.uses.fonts`
  (`inter`, `barlow-condensed`, `bebas-neue`). The dashboard helper adds
  `<id>.css` to the page while that dashboard is open. A recipe dashboard is
  created and removed by the integration, so its fonts belong here too. A
  dashboard the integration does not own (Residence) gets its fonts from Selora
  OS, so it keeps them when this integration is removed.

Every font is licensed under the SIL Open Font License 1.1, which allows
bundling. Each folder carries its font's license as `OFL.txt`.

The folder name carries the upstream version. The stylesheets' font URLs are
relative and carry no query string, and the files are served with long-lived
cache headers. A new font version therefore needs a new folder, otherwise
browsers keep serving the old file.

## Source

Taken from each font's upstream repository or release, never from Google's CSS
API.

**Inter 4.1** from https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip,
files `web/InterVariable.woff2` and `LICENSE.txt` (shipped as `OFL.txt`). The
panel uses weights 400 to 800. The variable font covers them all in 352 KB, while
static files for 400 to 700 alone would take 455 KB.

**Barlow Condensed 1.422** from tag `1.422` of https://github.com/jpt/barlow,
files `fonts/woff2/BarlowCondensed-{Regular,Medium,SemiBold,Bold,ExtraBold}.woff2`
(weights 400 to 800) and `OFL.txt`. A browser downloads only the weights a page
uses.

**Bebas Neue** (the 2018 DharmaType release, one weight) from commit `46e72ce`
of https://github.com/dharmatype/Bebas-Neue, which has no tags: files
`fonts/BebasNeue(2018)ByDhamraType/woff2-cffbased/BebasNeue-Regular.woff2` and
`OFL.txt`.

## SHA-256

```
693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3  inter-4.1/InterVariable.woff2
262481e844521b326f5ecd053e59b98c8b2da78c8ee1bdbb6e8174305e54935a  inter-4.1/OFL.txt
61ab1c8b3c010a33a0da2b59a7a9f594775d0c992d2dc64b50cd6339b4f3d3ac  barlow-condensed-1.422/BarlowCondensed-Regular.woff2
8b0b644245c0dcb466ef855f77ae775fe6b441a02ae9bc8d5b1740014682798b  barlow-condensed-1.422/BarlowCondensed-Medium.woff2
21a97c42410e968fbb5bd5d413ad1da01c21d1efce0eb51f03cdcbc899c51459  barlow-condensed-1.422/BarlowCondensed-SemiBold.woff2
b8c0e6116eab19c30e2529326bc6a459e7c851a9881acc7215dab22ec8014176  barlow-condensed-1.422/BarlowCondensed-Bold.woff2
40efddd30fa59eccb10948e8aa9aa795efd00c582441016dafc38532265cb9b3  barlow-condensed-1.422/BarlowCondensed-ExtraBold.woff2
186d750eb496a4c17a76385f82be6aea2ac1cf2de074a811d63786cf374ea73f  barlow-condensed-1.422/OFL.txt
395cb0944c3d0ada8beb178b9e9a9887e75f76302544abeaaf1f1ef4b3a0b19b  bebas-neue-46e72ce/BebasNeue-Regular.woff2
72082f6cb4d04be2ecf7cc7d9e1e7d73787f0af8a5a278a47cade70c16b78341  bebas-neue-46e72ce/OFL.txt
```

Check with `shasum -a 256 -c` from this folder, feeding it the block above.
