Windows OCR runtime — notices and source materials

FileNest launches Tesseract 5.5.3 as a separate executable. The upstream
Windows installer dated 2026-07-24 supplies its DLLs. The doc directory
above this folder contains Tesseract's own LICENSE and AUTHORS. The
tessdata directory contains the license for the Korean and English models.

JBIG-KIT 2.1
Copyright 1995–2014 Markus Kuhn. libtiff loads libjbig-0.dll. The notices
in libjbig/jbig.c and jbig85.c specify GPL version 2 or any later version.
The jbigkit folder contains the upstream source archive, COPYING, ANNOUNCE,
the MSYS2 mingw-w64-jbigkit 2.1-5 PKGBUILD and its five patches. The DLL
identifies JBIG-KIT 2.1 and the MSYS2 GCC 13.2.0 toolchain. The recipe was
updated for the MSYS2 libtool rebuild on the DLL's recorded build date,
2023-08-18. SHA256SUMS identifies the supplied source materials. The
archive and five patches match all six checksums in the recipe.

To build the library, copy the contents of jbigkit to a work directory
in an MSYS2 MINGW64 build environment, install the recipe's build
dependencies and run makepkg-mingw -s from that directory. PKGBUILD lists
the patch order and the make and installation commands. The source also
contains documentation and test programs.

https://www.cl.cam.ac.uk/~mgk25/jbigkit/
https://github.com/msys2/MINGW-packages/tree/828182ad91f260eba55f388ef5f9d310e888711c/mingw-w64-jbigkit

Other shared libraries

• libintl-8.dll — GNU gettext runtime 1.0. See gettext/ for the libintl
  license, authors, source archive, MSYS2 recipe and six patches.
  The included gettext-1.0.tar.lz matches the MSYS2 source checksum.
  https://github.com/msys2/MINGW-packages/tree/efb77424dfbeaaa22d96621274765d7ab5a3344f/mingw-w64-gettext

• libunistring-5.dll — GNU libunistring 1.4.2. The libunistring folder
  contains licenses, authors, the upstream source archive and MSYS2 recipe.
  The included libunistring-1.4.2.tar.gz matches the MSYS2 source checksum.
  https://github.com/msys2/MINGW-packages/tree/444a05940f3f4a6232f6c2a9c5aa14580651e5a9/mingw-w64-libunistring

• liblzma-5.dll — XZ Utils 5.8.3. Upstream licenses liblzma under 0BSD.
  The xz folder includes the source archive, recipe, notices and authors.
  https://github.com/tukaani-project/xz/releases/tag/v5.8.3

• libiconv-2.dll — GNU libiconv 1.19. The libiconv folder contains authors,
  license texts, the MSYS2 recipe, its patches and iconv.pc. The recipe
  identifies the original upstream source archive by SHA-256.
  https://ftp.gnu.org/gnu/libiconv/libiconv-1.19.tar.gz
  https://github.com/msys2/MINGW-packages/tree/045d46aedb9fdbd93b0900b1e20c1a6c73f23072/mingw-w64-libiconv

• libidn2-0.dll — GNU libidn2 2.3.8. Its library may be used under
  LGPL-3.0-or-later or GPL-2.0-or-later. The libidn2 folder includes the
  license texts, AUTHORS and the MSYS2 recipe with source checksum.
  https://ftp.gnu.org/gnu/libidn/libidn2-2.3.8.tar.gz
  https://github.com/msys2/MINGW-packages/tree/83eed715521d7d7c292d34fb80c29a720b534769/mingw-w64-libidn2

• libgcc_s_seh-1.dll and libstdc++-6.dll — GCC runtime libraries. The
  gcc-runtime folder includes GPLv3 and the GCC Runtime Library Exception
  version 3.1. https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html

Runtime DLLs are separate files next to tesseract.exe. Compatible modified
versions may be substituted there. FileNest does not verify their hashes
at launch. The identification checksums below refer to the upstream DLLs
examined for this release.

Upstream Windows OCR installer
https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.3
SHA-256 bee9e3434bd94fd65387d9be28cd467a41f61b1275383b55b0f59a1331270ae4

DLL SHA-256
275a827ba6839d47cfdbe059db1b1b403a92ff26e2b76a29362915487868bef2  libjbig-0.dll
0537c3dd2378218508ebe3cc416d72a99ee2d24ae1c5525e23458f32544ef861  libintl-8.dll
b91e2850d3668d4931056a8f4d35783b8ec3eea3735485108a936a072cd16071  libunistring-5.dll
dc9edb9bd83b0371fe68d96cb3e70cd17b7a5aba958326a18f8210cb812432e9  liblzma-5.dll
7a282a854e01be726c6cccfe46f548c716aa45b3014818468253aaa4efbcd067  libiconv-2.dll
9880b52651a0247640a2531d777380f7c35fac7efa7e3979b265ddcb78db8642  libidn2-0.dll
