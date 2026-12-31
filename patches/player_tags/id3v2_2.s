@ Reads the UTF-16 texts of ID3v2.2 tags with the code for v2.3. Replaces the stock code for them, at 0x104 in the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ UTF16, text + 0x5f4 - 0x104	@ in id3.s. r4: LINE, r5: bytes left in the frame, sl: version
	.equ LOOP, text + 0x18c - 0x104
	.equ TAG_FLAGS, 5
	.equ ENCODING, 10
	.equ UNSYNCHRONISED, 0x30000	@ as in id3.s
	.equ VERSION, 3			@ v2.2 is the same here

	.text
@ r0: encoding, r6: bytes left in the frame, r7: number of texts found
text:
	strb	r0, [r4, #ENCODING]
	mov	r5, r6
	mov	r8, r7
	bl	UTF16
	mov	r7, r8
	b	LOOP

@ Replaces the jump to the loop. The first frame overwrites the flags.
	.org	0x10
start:
	mov	sl, #VERSION
	ldrb	r0, [r4, #TAG_FLAGS]
	tst	r0, #0x80
	it	ne
	orrne	sl, #UNSYNCHRONISED
	b	LOOP
