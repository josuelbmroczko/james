"""Gera james.ico (rosto do James: fundo escuro e dois olhos azuis) sem precisar de bibliotecas."""
import os
import struct


def pixels(n):
    fundo, olho, brilho = (18, 11, 9, 255), (255, 163, 74, 255), (255, 200, 140, 255)  # BGRA
    img = []
    r = n * 0.22  # raio do canto arredondado
    for y in range(n - 1, -1, -1):  # BMP é de baixo pra cima
        for x in range(n):
            dx, dy = min(x, n - 1 - x), min(y, n - 1 - y)
            if dx < r and dy < r and (r - dx) ** 2 + (r - dy) ** 2 > r * r:
                img.append((0, 0, 0, 0))
                continue
            c = fundo
            for cx in (0.34, 0.66):
                ex, ey = abs(x / n - cx) / 0.11, abs(y / n - 0.5) / 0.22
                if ex ** 2 + ey ** 4 <= 1:
                    c = olho if ex ** 2 + ey ** 4 > 0.25 else brilho
            img.append(c)
    return b"".join(struct.pack("4B", *p) for p in img)


def ico(destino, tamanhos=(16, 32, 48, 64, 256)):
    imagens = []
    for n in tamanhos:
        cab = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, 0, 0, 0, 0, 0)
        mascara = b"\x00" * (((n + 31) // 32) * 4 * n)
        imagens.append(cab + pixels(n) + mascara)
    saida = struct.pack("<HHH", 0, 1, len(tamanhos))
    pos = 6 + 16 * len(tamanhos)
    for n, dados in zip(tamanhos, imagens):
        saida += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(dados), pos)
        pos += len(dados)
    with open(destino, "wb") as f:
        f.write(saida + b"".join(imagens))


if __name__ == "__main__":
    ico(os.path.join(os.path.dirname(os.path.abspath(__file__)), "james.ico"))
    print("james.ico criado")
