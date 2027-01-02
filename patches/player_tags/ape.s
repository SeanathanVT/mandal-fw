@ Finds an APE tag at the end of a file or before an ID3v1 tag. Stock reads the ID3v1 tag first, and then ignores the APE tag.
@ One source for the four copies of the parser. The offsets are those of its bank, and only the parts below replace stock code.
@ player_patch.py defines READER and SHIFT, as in formats.s, and APE, the address of the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ READ, bank + READER + SHIFT + 0x11a - APE	@ r0: buffer, r1: size
	.equ ID3V1, bank - 0x60000 + 0x5e
	.equ ITEMS, bank + 0x282	@ r4: ITEM_SIZE, r6: 0, r7: number of items
	.equ SEEK, bank + READER + SHIFT + 0x1d6 - APE	@ r0: distance, r1: 0
	.equ TEXT, bank + 0xc0004	@ in text.s
	.equ SYSTEM, bank + 0x42e
	.equ OFFSET, bank + 0x3e8	@ stock pointers: to the position in the sector
	.equ SECTOR, bank + 0x3ec
	.equ MOUNT, bank + 0x3f0
	.equ FILE, bank + 0x3f4
	.equ TARGET, bank + 0x40c	@ as in id3.s
	.equ POSITION, bank + 0x3f8
	.equ FILE_SIZE, bank + 0x410
	.equ ITEM_SIZE, bank + 0x414
	.equ LINE, bank + 0x418
	.equ NAME, bank + 0x438		@ "APETAGEX"
	.equ FOOTER_SIZE, 32
	.equ TAG_SIZE, 12		@ in the footer, with the number of items behind it
	.equ ID3V1_SIZE, 128
	.equ SEEK_FILE, 0xb
	.equ READ_FILE, 0xd

	.text
	.balign	4
bank:
@ r0: end of the tag. Returns 0 if there is no tag, or no known field in it.
	.org	0x1d6
tag:
	push	{r3, r4, r5, r6, r7, r8, r9, lr}
	mov	r8, r0
	subs	r0, #FOOTER_SIZE
	bl	go_to
	ldr	r5, LINE
	mov	r0, r5
	movs	r1, #FOOTER_SIZE
	bl	READ
	b	1f
none:
	movs	r0, #0
	.org	0x1f4
return:					@ stock code after ITEMS ends here, too
	pop	{r3, r4, r5, r6, r7, r8, r9, pc}
1:	ldrd	r0, r1, [r5]
	ldrd	r2, r3, NAME
	cmp	r0, r2
	it	eq
	cmpeq	r1, r3
	bne	none
	ldrd	r0, r7, [r5, #TAG_SIZE]
	cmp	r7, #0
	beq	none
	subs	r0, r8, r0
	blo	none
	bl	go_to
	ldr	r4, ITEM_SIZE
	movs	r6, #0
	b	ITEMS

@ r0: position in the file
go_to:
	push	{r3, lr}
	ldr	r1, POSITION
	str	r0, [r1]
	ubfx	r2, r0, #0, #9
	ldr	r1, OFFSET
	strh	r2, [r1]
	subs	r1, r0, r2
	movs	r2, #0
	movs	r0, #SEEK_FILE
	bl	1f
	ldr	r1, SECTOR
	mov	r2, #512
	movs	r0, #READ_FILE
	bl	1f
	pop	{r3, pc}
1:	str	r0, [sp]
	ldr	r0, MOUNT
	ldr	r3, [r0]
	ldr	r0, FILE
	ldr	r0, [r0]
	b	SYSTEM

@ Reads the text of an item. r4: ITEM_SIZE, r6: number of texts found
	.org	0x2b2
	adds	r0, r6, #1		@ unchanged
	uxtb	r6, r0			@ unchanged
	ldr	r0, TARGET
	ldr	r0, [r0]
	ldr	r1, [r4]
	movs	r2, #0			@ UTF-8
	bl	TEXT
	movs	r1, #0
	bl	SEEK			@ what the field has no room for
	b	bank + 0x336

@ The end of the parser. Returns 1 if a tag was found.
	.org	0x3c8
	ldr	r0, FILE_SIZE
	ldr	r0, [r0]
	bl	tag
	cbnz	r0, 1f
	ldr	r0, FILE_SIZE
	ldr	r0, [r0]
	subs	r0, #ID3V1_SIZE
	bl	tag
	cbnz	r0, 1f
	bl	ID3V1
1:	pop	{r3, pc}
