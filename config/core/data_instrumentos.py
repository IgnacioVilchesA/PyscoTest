"""Catalogo fiel de los 4 instrumentos psicologicos extraidos de los documentos fuente."""

INSTRUMENTOS_CATALOGO = [
    {
        'codigo': 'bis-11',
        'nombre': 'Escala de Impulsividad de Barratt (BIS-11)',
        'descripcion': (
            'Evalua comportamiento impulsivo como caracteristica de la personalidad '
            '(30 items, autoaplicado).'
        ),
        'instrucciones': (
            'Las personas son diferentes en cuanto a la forma en que se comportan y piensan en '
            'distintas situaciones. Ésta es una prueba para medir alguna de las formas en que '
            'usted actúa y piensa. No se detenga demasiado tiempo en ninguna de las oraciones. '
            'Responda rápida y honestamente.'
        ),
        'tipo_respuesta': 'likert_4',
        'preguntas': [
            {
                'orden': idx,
                'texto': texto,
                'seccion': 'Cuestionario BIS-11',
                'instruccion_seccion': '',
                'opciones': [
                    ('Nunca (1)', 1),
                    ('Casi nunca (2)', 2),
                    ('A veces (3)', 3),
                    ('Siempre (4)', 4),
                ],
            }
            for idx, texto in enumerate(
                [
                    'Planifico mis tareas con cuidado',
                    'Hago las cosas sin pensarlas',
                    'Casi nunca me tomo las cosas a pecho (no me perturbo con facilidad)',
                    'Mis pensamientos pueden tener gran velocidad (tengo pensamientos que van muy rápido en mi mente)',
                    'Planifico mis viajes con antelación',
                    'Soy una persona con autocontrol',
                    'Me concentro con facilidad (se me hace fácil concentrarme)',
                    'Ahorro con regularidad',
                    'Se me hace difícil estar quieto/a por largos períodos de tiempo',
                    'Pienso las cosas cuidadosamente',
                    'Planifico para tener un trabajo fijo (me esfuerzo por asegurarme de que tendré dinero para pagar mis gastos)',
                    'Digo las cosas sin pensarlas',
                    'Me gusta pensar sobre problemas complicados (me gusta pensar sobre problemas complejos)',
                    'Cambio de trabajo frecuentemente (no me quedo en el mismo trabajo por largos períodos de tiempo)',
                    'Actúo impulsivamente',
                    'Me aburro con facilidad tratando de resolver problemas en mi mente (me aburre pensar en algo por demasiado tiempo)',
                    'Visito al médico y al dentista con regularidad',
                    'Hago las cosas en el momento en que se me ocurren',
                    'Soy una persona que piensa sin distraerse (puedo enfocar mi mente en una sola cosa por mucho tiempo)',
                    'Cambio de vivienda a menudo (me mudo con frecuencia o no me gusta vivir en el mismo sitio por mucho tiempo)',
                    'Compro cosas impulsivamente',
                    'Termino lo que empiezo',
                    'Camino y me muevo con rapidez',
                    'Resuelvo los problemas experimentando (resuelvo los problemas empleando una posible solución y viendo si funciona)',
                    'Gasto en efectivo o a crédito más de lo que gano (gasto más de lo que gano)',
                    'Hablo rápido',
                    'Tengo pensamientos extraños cuando estoy pensando (a veces tengo pensamientos irrelevantes cuando pienso)',
                    'Me interesa más el presente que el futuro',
                    'Me siento inquieto/a en clases o charlas (me siento inquieto/a si tengo que oír a alguien hablar demasiado tiempo)',
                    'Planifico el futuro (me interesa más el futuro que el presente)',
                ],
                start=1,
            )
        ],
    },
    {
        'codigo': 'idare',
        'nombre': 'Inventario de Ansiedad Rasgo-Estado (IDARE)',
        'descripcion': (
            'Evalua dos formas independientes de ansiedad: Ansiedad como estado y '
            'Ansiedad como rasgo (40 items, autoaplicado).'
        ),
        'instrucciones': (
            'Este inventario consta de dos partes (40 afirmaciones en total). '
            'Siga atentamente las instrucciones indicadas al inicio de cada parte.'
        ),
        'tipo_respuesta': 'likert_4_secciones',
        'preguntas': [
            *[
                {
                    'orden': idx,
                    'texto': texto,
                    'seccion': 'PARTE 1: Ansiedad como Estado',
                    'instruccion_seccion': (
                        'PARTE 1: Algunas expresiones que las personas usan para describirse aparecen abajo. '
                        'Lea cada frase y marque con una X la alternativa que indique como se siente ahora mismo, '
                        'o sea, en estos momentos. No hay respuestas buenas o malas, no use mucho tiempo en '
                        'contestar, pero trate de ser sincero y elija las alternativas que mejor describan sus sentimientos.'
                    ),
                    'opciones': [
                        ('No', 1),
                        ('Un poco', 2),
                        ('Bastante', 3),
                        ('Mucho', 4),
                    ],
                }
                for idx, texto in enumerate(
                    [
                        'Me siento calmado',
                        'Me siento seguro',
                        'Estoy tenso',
                        'Estoy disgustado',
                        'Me siento a gusto',
                        'Me siento alterado',
                        'Estoy alterado por algún posible contratiempo',
                        'Me siento descansado',
                        'Me siento ansioso',
                        'Me siento cómodo',
                        'Me siento con confianza en mí mismo',
                        'Me siento nervioso',
                        'Estoy agitado',
                        'Me siento a punto de explotar',
                        'Me siento relajado',
                        'Me siento satisfecho',
                        'Estoy preocupado',
                        'Me siento excitado y aturdido',
                        'Me siento alegre',
                        'Me siento bien',
                    ],
                    start=1,
                )
            ],
            *[
                {
                    'orden': idx,
                    'texto': texto,
                    'seccion': 'PARTE 2: Ansiedad como Rasgo',
                    'instruccion_seccion': (
                        'PARTE 2: Algunas expresiones que las personas usan para describirse aparecen abajo. '
                        'Lea cada frase y marque con una X la alternativa que indique como se siente generalmente. '
                        'No hay respuestas buenas o malas, no utilice mucho tiempo en responder, pero describa lo '
                        'mejor que pueda como se siente generalmente.'
                    ),
                    'opciones': [
                        ('Nunca', 1),
                        ('Algunas veces', 2),
                        ('Casi siempre', 3),
                        ('Siempre', 4),
                    ],
                }
                for idx, texto in enumerate(
                    [
                        'Me siento bien',
                        'Me canso rápidamente',
                        'Siento ganas de llorar',
                        'Quisiera ser más feliz',
                        'Me pierdo cosas por no poder decidirme rápidamente',
                        'Me siento descansado',
                        'Soy una persona "tranquila, serena y sosegada"',
                        'Siento que las dificultades se amontonan al punto de no poder soportarlas',
                        'Me preocupo demasiado por cosas sin importancia',
                        'Soy feliz',
                        'Me inclino a tomar las cosas muy a pecho',
                        'Me falta confianza en mí mismo',
                        'Me siento seguro',
                        'Trato de evitar enfrentar una crisis o dificultad',
                        'Me siento melancólico',
                        'Estoy satisfecho',
                        'Algunas ideas poco importantes pasan por mi mente',
                        'Me afectan tanto los desengaños que no me los puedo quitar de la cabeza',
                        'Soy una persona estable',
                        'Cuando pienso en los asuntos que tengo entre manos me pongo tenso y alterado',
                    ],
                    start=21,
                )
            ],
        ],
    },
    {
        'codigo': 'pid-5-bf',
        'nombre': 'Inventario de Personalidad del DSM-5 - Versión Breve (PID-5-BF)',
        'descripcion': (
            'Evalua 5 grandes dominios desadaptativos de personalidad en adultos: Afecto negativo, '
            'Desapego, Antagonismo, Desinhibicion y Psicoticismo (25 reactivos).'
        ),
        'instrucciones': (
            'Esta es una lista de frases sobre formas de ser, sentir o actuar. Lea cada enunciado con atención '
            'y marque con una cruz (X) la alternativa que mejor describa cómo es usted habitualmente: '
            'A: Nunca / Totalmente falso (0) | B: Casi nunca / A veces falso (1) | '
            'C: A veces / En cierto modo cierto (2) | D: Siempre / Muy cierto (3).'
        ),
        'tipo_respuesta': 'likert_4',
        'preguntas': [
            {
                'orden': idx,
                'texto': texto,
                'seccion': 'Cuestionario PID-5-BF',
                'instruccion_seccion': '',
                'opciones': [
                    ('A (0) - Nunca / Totalmente falso', 0),
                    ('B (1) - Casi nunca / A veces falso', 1),
                    ('C (2) - A veces / En cierto modo cierto', 2),
                    ('D (3) - Siempre / Muy cierto', 3),
                ],
            }
            for idx, texto in enumerate(
                [
                    'La gente me describiría como imprudente',
                    'Creo que actúo totalmente por impulso',
                    'Aunque sé que no está bien, no puedo dejar de tomar decisiones impulsivas',
                    'A menudo pienso que nada de lo que hago importa en realidad',
                    'Otros me consideran irresponsable',
                    'No se me da bien planificar con antelación',
                    'Mis ideas suelen carecer de sentido para los demás',
                    'Me preocupo por casi todo',
                    'Me emociono fácilmente, a menudo por motivos nimios',
                    'Temo estar solo en la vida más que cualquier otra cosa',
                    'Me empeño en hacer las cosas de una sola forma, aunque esté claro que así no funciona',
                    'He visto cosas que en realidad no estaban allí',
                    'Me mantengo alejado de las relaciones románticas',
                    'No me interesa hacer amigos',
                    'Me irritan fácilmente toda suerte de cosas',
                    'No me gusta intimar mucho con las personas',
                    'Me importa poco herir los sentimientos de los demás',
                    'Rara vez me entusiasmo con algo',
                    'Ansío que me presten atención',
                    'A menudo tengo que tratar con personas menos importantes que yo',
                    'A menudo pienso cosas que tienen sentido para mí pero que otras personas dicen que son raras',
                    'Utilizo a las personas para lograr lo que quiero',
                    'A menudo estoy «concentrado» y luego, cuando vuelvo en mí, veo que ha pasado mucho tiempo',
                    'Las cosas que me rodean me suelen parecer irreales o más reales de lo normal',
                    'Me resulta fácil aprovecharme de los demás',
                ],
                start=1,
            )
        ],
    },
    {
        'codigo': 'kostick',
        'nombre': 'Inventario de Preferencias y Percepciones de Kostick (PAPI)',
        'descripcion': (
            'Inventario de eleccion forzada de 90 pares de afirmaciones sobre preferencias '
            'y percepciones laborales.'
        ),
        'instrucciones': (
            'Hay 90 pares de frases, donde usted debe escoger de cada par aquella frase que sea más afín '
            'con su forma de ser o de pensar. A veces tendrá la impresión de que ninguna refleja esa afinidad, '
            'o por el contrario, que ambas lo hacen; en todo caso debe optar siempre por una de las dos. '
            'Asegúrese que elige una respuesta de cada par. NO PUEDE DEJAR ELECCIONES SIN RESPONDER. '
            'CONTESTE RAPIDAMENTE Y CON SINCERIDAD.'
        ),
        'tipo_respuesta': 'eleccion_forzada_ab',
        'preguntas': [
            {
                'orden': idx,
                'texto': f'Par {idx}: Seleccione la afirmación que mejor lo describe',
                'seccion': 'Pares de Elección Forzada',
                'instruccion_seccion': '',
                'opciones': [
                    (f'(A) {opcion_a}', 1),
                    (f'(B) {opcion_b}', 2),
                ],
            }
            for idx, (opcion_a, opcion_b) in enumerate(
[               ('Me esfuerzo y trabajo con empeño', 'Trato de variar la ejecución de mi trabajo'),
                (               'Normalmente estoy dispuesto para trabajar y con muchos planes',
                                'Me agrada ver mi trabajo concluido'),
                (               'Me agrada ayudar a otros a solucionar problemas',
                                'Deseo hacer trabajos que me desafíen'),
                (               'Aunque no me pregunten me agrada hablar de mi trabajo',
                                'Me agrada indicar a los otros cómo hacer las cosas'),
                ('Me adapto al grupo en que me encuentro', 'Me agrada ser notado por las personas'),
                (               'Me preocupa la idea de no ser del agrado de alguien',
                                'Me agrada formar parte de grupos'),
                ('Normalmente estoy de buen humor', 'Trato de ser del agrado de otras personas'),
                (               'Me agrada decirle a las personas cuando están equivocadas',
                                'Los disgustos no interfieren en mi desempeño'),
                (               'Acostumbro a estar callado ante un superior',
                                'Acostumbro a decirles a las personas cuando ellas me incomodan'),
                ('Me agrada seguir las normas de trabajo', 'Me gusta agradar a las personas'),
                ('Me agrada esforzarme en el trabajo', 'Me agrada ver mi trabajo organizado'),
                (               'Logro que las personas ejecuten trabajos',
                                'Me agrada que los trabajos exijan cambios'),
                ('Es grato para mí aconsejar a las personas', 'Me agrada concluir lo que comienzo'),
                ('Me agrada ser el centro de las atenciones', 'Me agrada ser mejor que los otros'),
                (               'Me agrada formar parte de un grupo',
                                'Me agrada enseñar a los otros lo que deben hacer'),
                ('Me agrada tener muchos amigos', 'Me agrada ser admirado y respetado'),
                ('Siempre soy una persona agradable', 'Me agrada trabajar en equipo'),
                (               'Me agrada llamar la atención a quien se equivoca',
                                'Me agrada recibir la atención de mis amigos'),
                ('Me agrada escuchar la opinión de mis colegas', 'Poseo un humor constante'),
                (               'Me agrada que me digan exactamente qué debo hacer',
                                'Me agrada discutir cuando tengo la razón'),
                ('Me esfuerzo al realizar un trabajo', 'Generalmente trabajo con alma y precisión'),
                (               'Hago que los otros trabajen con rapidez',
                                'Me agrada trabajar con personas organizadas'),
                ('Tomo decisiones fácil y rápidamente', 'Deseo tener siempre nuevas amistades'),
                ('Me agrada se el centro de las atenciones', 'Me agrada hacer una cosa cada vez'),
                ('Me agrada formar parte de un grupo', 'Tomo en serio las cosas que hago'),
                ('Me agrada tener amigos íntimos', 'Me agrada aconsejar a las personas'),
                ('Generalmente soy agradable', 'Soy divertido y lleno de vida'),
                ('Devuelvo “los golpes” que recibo', 'Me agrada escuchar la opinión del grupo'),
                ('Deseo que mi jefe me oriente', 'Me incomoda la indiferencia de las personas'),
                ('Me agrada recibir instrucciones detalladas', 'No soy temperamental'),
                ('Me agradan los trabajos difíciles', 'Me agrada desarrollar ideas'),
                (               'Me agrada tomar la iniciativa en mi trabajo',
                                'Me agrada ser minucioso en mi trabajo'),
                ('Me agrada tomar decisiones con prisa', 'Conservo mis cosas limpias y ordenadas'),
                ('Generalmente trabajo con rapidez', 'Me agrada conocer nuevos trabajos'),
                ('Me agrada formar parte de nuevos grupos', 'Siempre termino lo que comienzo'),
                ('Me agrada tener amigos íntimos', 'Me agrada ser mejor que los otros'),
                ('Poseo un humor constante', 'Es un placer orientar a los colegas'),
                ('Me agrada decir lo que siento', 'Me agrada ser notado'),
                ('Me agrada respetar a las autoridades', 'Me agradan los trabajos en equipo'),
                ('Me agrada ser supervisado', 'Me agrada hacer amigos'),
                (               'Me esfuerzo y hago lo mejor que puedo',
                                'Soy una persona de fácil reracionamiento'),
                ('Considero que soy un buen líder', 'Pienso y planifico mucho'),
                ('Tomo decisiones con rapidez', 'Me agradan trabajos con pormenores'),
                ('Generalmente escribo deprisa', 'Siempre encuentro lo que busco'),
                ('Siempre estoy dispuesto', 'Me agrada experimentar cosas nuevas'),
                ('Me siento bien con un amigo', 'Me agrada ver concluido un trabajo'),
                ('Soy siempre agradable', 'Deseo ser bien considerado'),
                ('Me agrada defender mis ideas', 'Me agrada supervisar'),
                (               'Evito cambiar mis actitudes frente a supervisores',
                                'Generalmente soy notado por las personas'),
                ('Me agrada seguir los reglamentos', 'Me agrada estar con personas'),
                ('Trabajo con empeño', 'Me agrada practicar deportes'),
                ('Las personas hacen lo que pido', 'A las personas les agrada mi compañía'),
                ('Normalmente pienso y me decido pronto', 'Elaboro cuidadosamente mis ideas'),
                (               'Me agrada terminar luego lo que comienzo',
                                'Me agradan los trabajos que exigen precisión'),
                (               'Me grada que me juzguen incansable',
                                'Me agrada trabajar en un ambiente organizado'),
                ('Dificulto decir no', 'No me agrada la rutina'),
                ('Difícilmente me irrito', 'Siempre concluyo lo que comienzo'),
                ('Defiendo mis ideas', 'Deseo producir'),
                ('Me adapto a las personas', 'Me agrada dirigir personas'),
                ('Me agrada que programen mi trabajo', 'Soy solícito y cooperador'),
                ('Me agrada esforzarme en el trabajo', 'Me agradan los trabajos rápidos'),
                ('Me agrada coordinar trabajos', 'Me agrada practicar y asistir a juegos'),
                ('Pienso y decido luego', 'Me siento a gusto con extraños'),
                ('Trabajo rápido', 'Planifico con antecedencia'),
                ('Me agrada ser dinámico', 'Me agrada ser persistente'),
                ('Me agrada tratar con público', 'Me agrada ser organizado'),
                ('Pienso cuidadosa y lentamente', 'Siempre cambio lo que juzgo necesario'),
                ('Me agrada decir lo que siento', 'Generalmente termino lo que comienzo'),
                ('Me gusta agradar a mi jefe', 'Me agradan los trabajos difíciles'),
                ('Respeto las normas y reglamentos', 'Me agrada influenciar en las personas'),
                ('Persigo lo que quiero', 'Me disgusto fácilmente'),
                ('Me agrada tomar iniciativas', 'Generalmente como apurado'),
                ('Me agrada correr riesgos', 'Me agradan los ejercicios'),
                ('Difícilmente me detengo', 'Soy solícito y cooperador'),
                ('Me agrada practicar deportes', 'Me agrada prevenir situaciones'),
                ('Me agrada animar el ambiente', 'Me agrada ser meticuloso'),
                ('Prevengo los imprevistos', 'Organizo mi trabajo'),
                ('Me agrada observar detalles', 'Me agradan las tareas nuevas'),
                ('Evito ser diferente', 'Concluyo lo que comienzo'),
                ('Deseo recibir instrucciones', 'Deseo ser el mejor'),
                ('Trabajo con empeño', 'Me agrada liderar'),
                ('Soy sociable', 'Corro riesgos'),
                ('Me decido fácilmente', 'Hablo rápido'),
                ('Trabajo rápido', 'Me agradan los deportes'),
                ('Soy dinámico', 'Me agradan las fiestas'),
                ('Me agrada ayudar', 'Pienso mucho'),
                ('Me agrada planificar', 'Soy detallista'),
                ('Me agradan los pormenores', 'Soy organizado'),
                ('Pongo todo en su lugar', 'Soy rápido para cambiar'),
                ('Respeto las normas', 'Termino el trabajo')],
                start=1,
            )
        ],
    },
]
