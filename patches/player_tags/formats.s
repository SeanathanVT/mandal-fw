@ Tags the stock reader does not know: WAV files, and the text genre, disc number and 64-bit sizes of M4A files.
@ One source for the four copies of the reader. It follows the MP4 parser in that parser's bank.
@ player_patch.py defines READER and PARSER, the addresses of the reader's bank and of the MP4 parser's bank,
@ and SHIFT, how much further some functions are in playlist.ap.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, PARSER + 0x4e0
	.equ INIT, genre + READER + SHIFT + 0xf4 - HERE
	.equ READ, genre + READER + SHIFT + 0x11a - HERE	@ r0: buffer, r1: size
	.equ SEEK, genre + READER + SHIFT + 0x1d6 - HERE	@ r0: distance, r1: 0
	.equ PARSERS, READER + 0x314	@ one for each file kind
	.equ HEADER, READER + 0x53c
	.equ POSITION, READER + 0x588
	.equ FIELDS, READER + 0x590	@ points to the pointers to title, artist, album, genre, spare, track, then their sizes
	.equ SIZES, 0x18
	.equ TRACK_TEXT, 4 * 5
	.equ SPARE_SIZE, SIZES + 4
	.equ DISC, 0x6c			@ from the track text, as in guard.s
	.equ FIND_NAME, genre + 0x1e - 0x4e0
	.equ ATOM_SIZE, genre - 0x4e0	@ returns the size at HEADER
	.equ TEXT, genre + 0x40004 - 0x4e0	@ in text.s. r0: {size, destination}, r1: length, r2: 0
	.equ IS_UTF8, genre - 0x80000 + 0x480 - 0x4e0	@ in ape_name.s
	.equ ID3_V2_2, genre - 0xc0000 + 0x66 - 0x4e0	@ r0: end
	.equ ID3_V2_3, genre - 0xc0000 + 0x53c - 0x4e0	@ tag in id3.s. r0: end, r1: version
	.equ APE, 3
	.equ WAV, 8			@ and every unknown file
	.equ MAX_CHUNKS, 32

	.text
@ Replaces the call of FIND_NAME. r0: a name without its first letter. The text form is read like the number form.
genre:
	ldr	r2, [r0, #-1]
	ldr	r3, =0x6e6567a9		@ "©gen"
	cmp	r2, r3
	bne	1f
	movw	r2, #'n' | 'r' << 8
	strh	r2, [r0]
	movs	r2, #'e'
	strb	r2, [r0, #2]
1:	uxtb	r3, r2
	cmp	r3, #'a'		@ the album artist, whose name ends like that of the artist
	bne	2f
	mov	r0, #-1
	bx	lr
2:
	.if SHIFT
	b.w	disc
	.else
	b.w	FIND_NAME
	.endif

@ Replaces the call of ATOM_SIZE for the atoms of the file. A size of 1 means that 64 bits follow the name.
	.org	0x24
atom_size:
	push	{lr}
	bl	ATOM_SIZE
	cmp	r0, #1
	bne	1f
	ldr	r0, =HEADER
	movs	r1, #8
	bl	READ
	ldr	r0, =HEADER
	ldrd	r1, r0, [r0]
	rev	r0, r0
	subs	r0, #8			@ the caller takes off the other 8 bytes
	it	lo
	movlo	r0, #0
	cbz	r1, 1f
	movs	r0, #0			@ over 4 GB
1:	pop	{pc}

@ Replaces the call of the ID3v1 parser for MP3 files. The APE parser calls that one, too.
	.org	0x4a
mp3:
	movs	r1, #APE
@ Replaces the call of the parser. r1: the file kind. Returns 1 if the file was read.
parse:
	cmp	r1, #WAV
	ittt	lo
	ldrlo	r2, =PARSERS
	ldrlo	r2, [r2, r1, lsl #2]
	bxlo	r2
	push	{r4, r5, r6, r7, r8, r9, lr}
	ldr	r6, =FIELDS
	ldr	r6, [r6]
	bl	INIT
	ldr	r5, =HEADER
	ldr	r7, =POSITION
	movs	r1, #12
	bl	read_header
	ldr	r0, [r5]
	ldr	r1, =0x46464952		@ "RIFF"
	cmp	r0, r1
	bne	4f
	ldr	r0, [r5, #8]
	ldr	r1, =0x45564157		@ "WAVE"
	cmp	r0, r1
	bne	4f
	movs	r4, #MAX_CHUNKS
chunk:
	bl	open_chunk
	cbz	r0, done
	mov	r8, r2
	orr	r0, #0x20202020
	ldr	r1, =0x7473696c		@ "list"
	cmp	r0, r1
	beq	list
	ldr	r1, =0x20336469		@ "id3 "
	cmp	r0, r1
	beq	id3
next:
	mov	r0, r8
	bl	seek_to
	subs	r4, #1
	bne	chunk
done:
	movs	r0, #1
	pop	{r4, r5, r6, r7, r8, r9, pc}
4:	movs	r0, #0
	pop	{r4, r5, r6, r7, r8, r9, pc}

list:
	movs	r1, #4
	bl	read_header
	ldr	r0, [r5]
	ldr	r1, =0x4f464e49		@ "INFO"
	cmp	r0, r1
	bne	next
text:
	ldr	r0, [r7]
	adds	r0, #8
	cmp	r0, r8
	bhi	next
	bl	open_chunk
	cmp	r0, #0
	beq	done
	mov	r9, r2
	adr	r3, names
	movs	r2, #0
1:	ldr	ip, [r3, r2, lsl #2]
	cmp	ip, r0
	beq	2f
	adds	r2, #1
	cmp	r2, #6
	bne	1b
	b	3f
2:	cmp	r2, #4
	it	eq
	moveq	r2, #5
	adds	r3, r6, r2
	ldrb	r3, [r3, #SIZES]
	subs	r3, #1
	ble	3f
	ldr	r0, [r6, r2, lsl #2]
	ldrb	r2, [r0]
	cbnz	r2, 3f			@ the first text wins
	sub	sp, #16
	add	ip, r3, #1
	strd	ip, r0, [sp]
	ldr	ip, [r7]
	strd	r1, ip, [sp, #8]
	cmp	r1, r3
	it	hi
	movhi	r1, r3
	strb	r2, [r0, r1]
	bl	READ
	ldr	r2, [sp, #4]
	ldr	r0, [sp, #8]
	ldr	r1, [sp]
	subs	r0, r1
	bl	IS_UTF8
	cbz	r1, 4f
	movs	r0, #0
	ldr	r1, [sp, #12]
	bl	SEEK			@ read it again
	mov	r0, sp
	ldr	r1, [sp, #8]
	movs	r2, #0
	bl	TEXT
4:	add	sp, #16
3:	mov	r0, r9
	bl	seek_to
	b	text

id3:
	movs	r1, #10
	bl	read_header
	ldr	r0, [r5]
	lsls	r1, r0, #8
	ldr	r2, ='I' << 8 | 'D' << 16 | '3' << 24
	cmp	r1, r2
	bne	next
	lsrs	r1, r0, #24
	adds	r2, r5, #6
	movs	r3, #4
	movs	r0, #0
1:	ldrb	ip, [r2], #1
	orr	r0, ip, r0, lsl #7
	subs	r3, #1
	bne	1b
	ldr	r2, [r7]
	add	r0, r2
	cmp	r0, r8
	it	hi
	movhi	r0, r8
	cmp	r1, #3
	bhs	2f
	bl	ID3_V2_2
	b	done
2:	bl	ID3_V2_3
	b	done

@ Returns r0: the chunk's name, or 0 at the end of the file or for an impossible size, r1: its size, r2: its end.
open_chunk:
	push	{r3, lr}
	movs	r0, #0
	str	r0, [r5]
	movs	r1, #8
	bl	read_header
	ldrd	r0, r1, [r5]
	ldr	r2, [r7]
	adds	r2, r1
	it	cs
	movcs	r0, #0
	pop	{r3, pc}

@ r1: size
read_header:
	mov	r0, r5
	b.w	READ

@ Skip to position r0, rounded up to an even one. Never goes back.
seek_to:
	adds	r0, #1
	bic	r0, #1
	ldr	r1, [r7]
	subs	r0, r1
	it	ls
	bxls	lr
	movs	r1, #0
	b.w	SEEK

	.if SHIFT
@ Reads the disc number of an M4A file in playlist.ap, a number of two bytes, as text. r0: a name without its first letter.
@ Goes back to the start of the item, whose name the parser does not know.
disc:
	ldr	r2, [r0, #-1]
	ldr	r3, ='d' | 'i' << 8 | 's' << 16 | 'k' << 24
	cmp	r2, r3
	bne	1f
	ldr	r3, =FIELDS
	ldr	r3, [r3]
	ldrb	r2, [r3, #SPARE_SIZE]
	cbz	r2, 1f			@ the audiobook scan
	ldr	r2, [r3, #TRACK_TEXT]
	ldrb	r3, [r2, #DISC]
	cbnz	r3, 1f			@ the first one wins
	push	{r0, r1, r4, r5, r6, lr}
	mov	r4, r2
	ldr	r5, =POSITION
	ldr	r5, [r5]
	ldr	r6, =HEADER + 16
	mov	r0, r6
	movs	r1, #20
	bl	READ
	movs	r0, #0
	mov	r1, r5
	bl	SEEK
	ldrh	r0, [r6, #18]
	rev16	r0, r0
	cmp	r0, #99
	it	hi
	movhi	r0, #99
	movs	r2, #10
	udiv	r1, r0, r2
	mls	r0, r1, r2, r0
	add	r0, r1, r0, lsl #8
	movw	r1, #'0' | '0' << 8
	add	r0, r1
	str	r0, [r4, #DISC]
	pop	{r0, r1, r4, r5, r6, lr}
1:	b	FIND_NAME
	.endif

@ In the order of the fields. The track number has two names.
	.balign	4
names:	.ascii	"INAMIARTIPRDIGNRIPRTITRK"
	.pool
