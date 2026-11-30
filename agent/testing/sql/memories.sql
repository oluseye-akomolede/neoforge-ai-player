CREATE TABLE public.memories (
    id integer NOT NULL,
    bot_name character varying(64) NOT NULL,
    category character varying(32) NOT NULL,
    content text NOT NULL,
    embedding public.vector(768),
    metadata jsonb DEFAULT '{}'::jsonb,
    created_at timestamp without time zone DEFAULT now(),
    last_accessed timestamp without time zone DEFAULT now(),
    access_count integer DEFAULT 0
);
CREATE SEQUENCE public.memories_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.memories_id_seq OWNED BY public.memories.id;
ALTER TABLE ONLY public.memories ALTER COLUMN id SET DEFAULT nextval('public.memories_id_seq'::regclass);
ALTER TABLE ONLY public.memories
    ADD CONSTRAINT memories_pkey PRIMARY KEY (id);
CREATE INDEX idx_memories_bot ON public.memories USING btree (bot_name);
CREATE INDEX idx_memories_category ON public.memories USING btree (bot_name, category);
