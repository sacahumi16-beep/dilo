/*
 * Dilo.app: el lanzador de Dilo en macOS.
 *
 * Arranca `python -m dilo` con el Python del entorno del repo (.venv), dentro
 * de este mismo proceso. Es un ejecutable propio, y no un script, por una
 * razón: macOS da los permisos (Accesibilidad, micrófono) a la app que los
 * pide y la reconoce por la firma de este binario. El código de Dilo vive en
 * el repo, no aquí, así que cambiarlo no cambia la firma ni obliga a dar los
 * permisos otra vez. Cambiar ESTE archivo, sí: tócalo solo si hace falta.
 *
 * Dónde está el repo no va compilado: se lee de
 * ~/Library/Application Support/Dilo/python, que escribe construir.sh. Así,
 * mover la carpeta de Dilo tampoco cambia la firma.
 */

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <CoreFoundation/CoreFoundation.h>
#include <fcntl.h>
#include <limits.h>
#include <pwd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

/* Un aviso del sistema, sin AppKit: lo único que ve quien abrió la app si el
   arranque falla antes de que Dilo tenga ventana o icono. */
static void avisar(const char *titulo, const char *texto) {
    CFStringRef t = CFStringCreateWithCString(NULL, titulo, kCFStringEncodingUTF8);
    CFStringRef m = CFStringCreateWithCString(NULL, texto, kCFStringEncodingUTF8);
    CFOptionFlags respuesta;
    CFUserNotificationDisplayAlert(0, kCFUserNotificationStopAlertLevel, NULL, NULL,
                                   NULL, t, m, CFSTR("Entendido"), NULL, NULL,
                                   &respuesta);
    if (t) CFRelease(t);
    if (m) CFRelease(m);
}

static const char *casa(void) {
    const char *h = getenv("HOME");
    if (h && *h) return h;
    struct passwd *pw = getpwuid(getuid());
    return pw ? pw->pw_dir : "/";
}

/* Abierta desde el Finder, la app no tiene a dónde escribir errores: stderr
   es /dev/null. Un fallo antes de que Dilo abra su registro (un import roto,
   por ejemplo) se perdería sin dejar rastro, así que va a
   ~/Library/Logs/Dilo/arranque.log. Desde una terminal no se toca. */
static void registro_de_arranque(int argc, char **argv) {
    struct stat actual, nulo;
    int sin_salida = fstat(STDERR_FILENO, &actual) != 0
        || (stat("/dev/null", &nulo) == 0 && S_ISCHR(actual.st_mode)
            && actual.st_rdev == nulo.st_rdev);
    if (!sin_salida) return;

    char ruta[PATH_MAX];
    snprintf(ruta, sizeof ruta, "%s/Library/Logs/Dilo", casa());
    mkdir(ruta, 0755);
    strlcat(ruta, "/arranque.log", sizeof ruta);
    struct stat st;
    int grande = stat(ruta, &st) == 0 && st.st_size > 512 * 1024;
    int fd = open(ruta, O_WRONLY | O_CREAT | O_APPEND | (grande ? O_TRUNC : 0), 0644);
    if (fd < 0) return;
    dup2(fd, STDERR_FILENO);
    close(fd);

    char fecha[32];
    time_t ahora = time(NULL);
    strftime(fecha, sizeof fecha, "%Y-%m-%d %H:%M:%S", localtime(&ahora));
    dprintf(STDERR_FILENO, "---- %s · pid %d%s%s\n", fecha, (int)getpid(),
            argc > 1 ? " · " : "", argc > 1 ? argv[1] : "");
}

static int leer_python(char *destino, size_t n) {
    char ruta[PATH_MAX];
    snprintf(ruta, sizeof ruta, "%s/Library/Application Support/Dilo/python", casa());
    FILE *f = fopen(ruta, "r");
    if (!f) return 0;
    char *ok = fgets(destino, (int)n, f);
    fclose(f);
    if (!ok) return 0;
    destino[strcspn(destino, "\r\n")] = '\0';
    return destino[0] == '/' && access(destino, X_OK) == 0;
}

int main(int argc, char **argv) {
    registro_de_arranque(argc, argv);

    char python[PATH_MAX];
    if (!leer_python(python, sizeof python)) {
        avisar("Dilo no encuentra su carpeta",
               "Abre Terminal en la carpeta de Dilo y corre:\n\n"
               "empaquetar/mac/construir.sh\n\n"
               "Así Dilo.app sabe dónde está el código.");
        return 1;
    }

    PyStatus estado;
    PyPreConfig pre;
    PyPreConfig_InitPythonConfig(&pre);
    pre.utf8_mode = 1;          /* UTF-8 siempre, haya o no LANG */
    pre.use_environment = 0;
    estado = Py_PreInitialize(&pre);
    if (PyStatus_Exception(estado)) {
        avisar("Dilo no pudo arrancar", estado.err_msg ? estado.err_msg : "Python");
        Py_ExitStatusException(estado);
    }

    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.parse_argv = 0;           /* --ajustes es de Dilo, no de Python */
    config.use_environment = 0;      /* ni PYTHONPATH ni PYTHONHOME ajenos */
    config.user_site_directory = 0;
    config.safe_path = 1;            /* la carpeta actual no entra en sys.path */

    /* Con el ejecutable del .venv, Python encuentra su pyvenv.cfg y arranca
       con las dependencias y el código de Dilo, como `.venv/bin/python`. */
    char **args = NULL;
    estado = PyConfig_SetBytesString(&config, &config.program_name, python);
    if (PyStatus_Exception(estado)) goto fallo;
    estado = PyConfig_SetBytesString(&config, &config.executable, python);
    if (PyStatus_Exception(estado)) goto fallo;

    /* Los argumentos pasan tal cual (--ajustes), menos el -psn_ que macOS
       añadía al abrir una app desde el Finder. */
    args = calloc((size_t)argc + 1, sizeof *args);
    if (!args) {
        estado = PyStatus_NoMemory();
        goto fallo;
    }
    int n = 0;
    for (int i = 0; i < argc; i++) {
        if (i > 0 && strncmp(argv[i], "-psn_", 5) == 0) continue;
        args[n++] = argv[i];
    }
    estado = PyConfig_SetBytesArgv(&config, n, args);
    free(args);
    if (PyStatus_Exception(estado)) goto fallo;
    estado = PyConfig_SetString(&config, &config.run_module, L"dilo");
    if (PyStatus_Exception(estado)) goto fallo;

    estado = Py_InitializeFromConfig(&config);
    if (PyStatus_Exception(estado)) goto fallo;
    PyConfig_Clear(&config);
    return Py_RunMain();

fallo:
    PyConfig_Clear(&config);
    if (PyStatus_IsExit(estado)) return estado.exitcode;
    avisar("Dilo no pudo arrancar",
           estado.err_msg ? estado.err_msg : "No se pudo preparar Python.");
    Py_ExitStatusException(estado);
}
