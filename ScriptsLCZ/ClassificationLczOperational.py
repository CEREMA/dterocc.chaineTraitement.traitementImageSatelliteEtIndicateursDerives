#!/usr/bin/env python
# -*- coding: utf-8 -*-

#############################################################################################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.                                                                               #
#############################################################################################################################################

#############################################################################################################################################
#                                                                                                                                           #
# SCRIPT QUI ETABLIT UNE CLASSIFICATION LCZ À PARTIR DE DIVERS INDICATEURS (METHODE SATLCZ)                                                 #
#                                                                                                                                           #
#############################################################################################################################################

"""
Nom de l'objet : ClassificationLczOperational.py
Description :
-------------
Objectif : établir une classification LCZ (sous format vecteur) à partir de divers indicateurs (également sous format vecteurs)
Remarque : version opérationnelle de l'application ClassificationLCZ, avec utilisation du SQL pour établir la classification LCZ

-----------------
Outils utilisés :

------------------------------
Historique des modifications :
15/04/2021 : création

-----------------------
A réfléchir / A faire :

"""

# Import des bibliothèques Python
from __future__ import print_function
import os, sys, argparse
from Lib_display import bold,red,green,yellow,blue,magenta,cyan,endC,displayIHM
from Lib_file import removeVectorFile
from Lib_log import timeLine
from Lib_postgis import createDatabase, importVectorByOgr2ogr, openConnection, executeQuery, closeConnection, exportVectorByOgr2ogr, dropDatabase

# Niveau de debug (variable globale)
debug = 3

########################################################################
# FONCTION classificationLczSql()                                      #
########################################################################
def classificationLczSql(input_division, input_hre, input_ocs, output_lcz, id_field="id", epsg=2154, format_vector="ESRI Shapefile", postgis_ip_host="localhost", postgis_num_port=5432, postgis_user_name="postgres", postgis_password="postgres", postgis_database_name="lcz_db", postgis_schema_name="public", postgis_encoding="UTF-8", path_time_log="", save_results_intermediate=False, overwrite=True):
    """
    # ROLE :
    #     établie une classification LCZ via SQL, en utilisant la méthode dite opérationnelle
    #
    # ENTREES DE LA FONCTION :
    #     input_division : fichier de découpage morphologique (entrée vecteur)
    #     input_hre : fichier de l'indicateur HRE (entrée vecteur)
    #     input_ocs : fichier des indicateurs OCS (entrée vecteur)
    #     output_lcz : fichier de cartographie LCZ (sortie vecteur)
    #     id_field : champ ID du fichier de découpage morphologique. Par défaut : id
    #     epsg : code epsg du système de projection. Par défaut : 2154
    #     format_vector : format des fichiers vecteur. Par défaut : ESRI Shapefile
    #     postgis_ip_host : nom du serveur PostGIS. Par défaut : localhost
    #     postgis_num_port : numéro de port du serveur PostGIS. Par défaut : 5432
    #     postgis_user_name : nom d'utilisateur PostGIS. Par défaut : postgres
    #     postgis_password : mot de passe de l'utilisateur PostGIS. Par défaut : postgres
    #     postgis_database_name : nom de la base PostGIS. Par défaut : lcz_db
    #     postgis_schema_name : nom du schéma dans la base PostGIS. Par défaut : public
    #     postgis_encoding : l'encodage des fichiers pour l'import de vecteurs dans PostGIS. Par défaut : UTF-8
    #     path_time_log : fichier log de sortie, par défaut vide
    #     save_results_intermediate : fichiers temporaires conservés, par défaut = False
    #     overwrite : écrase si un fichier existant a le même nom qu'un fichier de sortie, par défaut = True
    #
    # SORTIES DE LA FONCTION :
    #     N.A.
    """

    if debug >= 3:
        print(bold + green + "Classification LCZ via SQL - Variables dans la fonction :" + endC)
        print(cyan + "    classificationLczSql() : " + endC + "input_division : " + str(input_division) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "input_hre : " + str(input_hre) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "input_ocs : " + str(input_ocs) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "output_lcz : " + str(output_lcz) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "id_field : " + str(id_field) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "epsg : " + str(epsg) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_ip_host : " + str(postgis_ip_host) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_num_port : " + str(postgis_num_port) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_user_name : " + str(postgis_user_name) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_password : " + str(postgis_password) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_database_name : " + str(postgis_database_name) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_schema_name : " + str(postgis_schema_name) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "postgis_encoding : " + str(postgis_encoding) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "    classificationLczSql() : " + endC + "overwrite : " + str(overwrite) + endC)

    # Définition des constantes
    LCZ_BUILT_LIMIT = 10
    LOW_OCS_LIMIT = 50
    LCZ_URBAN_VALUE = "urban"
    LCZ_NATURAL_VALUE = "natural"
    LCZ_LOW_LC_VALUE = "low_lc"
    SUFFIX_TEMP = "_temp"

    # Mise à jour du log
    starting_event = "classificationLczSql() : Début du traitement : "
    timeLine(path_time_log, starting_event)

    print(cyan + "classificationLczSql() : " + bold + green + "DEBUT DES TRAITEMENTS" + endC)

    # Définition des variables
    in_hre_field, out_hre_field = "mean_h", "hre"
    in_are_field, out_are_field = "mean_a", "are"
    in_bur_field, out_bur_field = "built", "bur"
    in_ror_field, out_ror_field = "mineral", "ror"
    in_bsr_field, out_bsr_field = "baresoil", "bsr"
    in_war_field, out_war_field = "water", "war"
    in_ver_field, out_ver_field = "veget", "ver"
    in_vhr_field, out_vhr_field = "veg_h_rate", "vhr"
    lcz_field, lcz_int_field = "lcz", "lcz_int"
    geom_field = "geom"
    div_table = "i_div"
    hre_table = "i_hre"
    ocs_table = "i_ocs"
    lcz_table = "o_lcz"

    # Nettoyage des traitements précédents
    if overwrite:
        if debug >= 3:
            print(cyan + "classificationLczSql() : " + endC + "Nettoyage des traitements précédents." + endC)
        removeVectorFile(output_lcz)
        dropDatabase(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)
    else:
        if os.path.exists(output_lcz):
            print(cyan + "classificationLczSql() : " + bold + yellow + "Le fichier de sortie existe déjà et ne sera pas regénéré." + endC)
            raise
        pass

    ####################################################################

    createDatabase(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)
    div_table = importVectorByOgr2ogr(postgis_database_name, input_division, div_table, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name, epsg=epsg, codage=postgis_encoding)
    hre_table = importVectorByOgr2ogr(postgis_database_name, input_hre, hre_table, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name, epsg=epsg, codage=postgis_encoding)
    ocs_table = importVectorByOgr2ogr(postgis_database_name, input_ocs, ocs_table, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name, epsg=epsg, codage=postgis_encoding)
    connection = openConnection(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)

    query = f"DROP TABLE IF EXISTS {lcz_table};\n"
    query += f"CREATE TABLE {lcz_table} AS\n"
    query += f"    SELECT d.{id_field} AS {id_field}, h.{in_hre_field} AS {out_hre_field}, h.{in_are_field} AS {out_are_field}, o.{in_bur_field} AS {out_bur_field}, o.{in_ror_field} AS {out_ror_field}, o.{in_bsr_field} AS {out_bsr_field}, o.{in_war_field} AS {out_war_field}, o.{in_ver_field} AS {out_ver_field}, o.{in_vhr_field} AS {out_vhr_field}, d.{geom_field} AS {geom_field}\n"
    query += f"    FROM {div_table} AS d, {hre_table} AS h, {ocs_table} AS o\n"
    query += f"    WHERE d.{id_field} = h.{id_field} AND d.{id_field} = o.{id_field};\n"

    query += f"ALTER TABLE {lcz_table} ADD COLUMN {lcz_field} VARCHAR(8);\n"
    query += f"ALTER TABLE {lcz_table} ADD COLUMN {lcz_int_field} SMALLINT;\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '{LCZ_URBAN_VALUE}' WHERE {out_bur_field} > {LCZ_BUILT_LIMIT};\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '{LCZ_NATURAL_VALUE}' WHERE {out_bur_field} <= {LCZ_BUILT_LIMIT};\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '{LCZ_LOW_LC_VALUE}' WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND ({out_bur_field} + {out_ror_field} + {out_bsr_field} + {out_war_field} + {out_ver_field}) <= {LOW_OCS_LIMIT};\n"

    query += f"UPDATE {lcz_table} SET {lcz_field} = '7', {lcz_int_field} = 7 WHERE {lcz_field} = '{LCZ_URBAN_VALUE}' AND ({out_hre_field} <= 9) AND ({out_bur_field} > 60) AND ({out_bsr_field} > ({out_ror_field} + {out_war_field} + {out_ver_field}));\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '8', {lcz_int_field} = 8 WHERE {lcz_field} = '{LCZ_URBAN_VALUE}' AND ({out_hre_field} <= 21) AND ({out_are_field} > 700) AND (({out_bur_field} + {out_ror_field}) > 40);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '9', {lcz_int_field} = 9 WHERE {lcz_field} = '{LCZ_URBAN_VALUE}' AND ({out_hre_field} <= 9) AND ({out_bur_field} <= 20);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '6', {lcz_int_field} = 6 WHERE {lcz_field} = '{LCZ_URBAN_VALUE}' AND ({out_hre_field} <= 9);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '5', {lcz_int_field} = 5 WHERE {lcz_field} = '{LCZ_URBAN_VALUE}' AND ({out_hre_field} > 9 AND {out_hre_field} <= 30);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '4', {lcz_int_field} = 4 WHERE {lcz_field} = '{LCZ_URBAN_VALUE}' AND ({out_hre_field} > 30);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '3', {lcz_int_field} = 3 WHERE {lcz_field} = '6' AND ({out_bur_field} > 40) AND (({out_bur_field} + {out_ror_field}) > 70);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '2', {lcz_int_field} = 2 WHERE {lcz_field} = '5' AND ({out_bur_field} > 40) AND (({out_bur_field} + {out_ror_field}) > 70);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = '1', {lcz_int_field} = 1 WHERE {lcz_field} = '4' AND ({out_bur_field} > 40) AND (({out_bur_field} + {out_ror_field}) > 70);\n"

    query += f"UPDATE {lcz_table} SET {lcz_field} = 'A', {lcz_int_field} = 11 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_ver_field} >= {out_ror_field}) AND ({out_ver_field} >= {out_bsr_field}) AND ({out_ver_field} >= {out_war_field})) AND ({out_vhr_field} > 50);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = 'B', {lcz_int_field} = 12 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_ver_field} >= {out_ror_field}) AND ({out_ver_field} >= {out_bsr_field}) AND ({out_ver_field} >= {out_war_field})) AND ({out_vhr_field} > 25 AND {out_vhr_field} <= 50);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = 'C', {lcz_int_field} = 13 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_ver_field} >= {out_ror_field}) AND ({out_ver_field} >= {out_bsr_field}) AND ({out_ver_field} >= {out_war_field})) AND ({out_vhr_field} > 10 AND {out_vhr_field} <= 25);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = 'D', {lcz_int_field} = 14 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_ver_field} >= {out_ror_field}) AND ({out_ver_field} >= {out_bsr_field}) AND ({out_ver_field} >= {out_war_field})) AND ({out_vhr_field} <= 10);\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = 'E', {lcz_int_field} = 15 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_ror_field} >= {out_bsr_field}) AND ({out_ror_field} >= {out_war_field}) AND ({out_ror_field} >= {out_ver_field}));\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = 'F', {lcz_int_field} = 16 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_bsr_field} >= {out_ror_field}) AND ({out_bsr_field} >= {out_war_field}) AND ({out_bsr_field} >= {out_ver_field}));\n"
    query += f"UPDATE {lcz_table} SET {lcz_field} = 'G', {lcz_int_field} = 17 WHERE {lcz_field} = '{LCZ_NATURAL_VALUE}' AND (({out_war_field} >= {out_ror_field}) AND ({out_war_field} >= {out_bsr_field}) AND ({out_war_field} >= {out_ver_field}));\n"

    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_hre_field} TYPE NUMERIC(12,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_are_field} TYPE NUMERIC(12,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_bur_field} TYPE NUMERIC(6,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_ror_field} TYPE NUMERIC(6,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_bsr_field} TYPE NUMERIC(6,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_war_field} TYPE NUMERIC(6,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_ver_field} TYPE NUMERIC(6,2);\n"
    query += f"ALTER TABLE {lcz_table} ALTER COLUMN {out_vhr_field} TYPE NUMERIC(6,2);\n"

    if debug >= 3:
        print(query)
    executeQuery(connection, query)

    closeConnection(connection)
    exportVectorByOgr2ogr(postgis_database_name, output_lcz, lcz_table, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name, format_type=format_vector)

    ####################################################################

    # Suppression des fichiers temporaires
    if not save_results_intermediate:
        if debug >= 3:
            print(cyan + "classificationLczSql() : " + endC + "Suppression des fichiers temporaires." + endC)
        dropDatabase(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)

    print(cyan + "classificationLczSql() : " + bold + green + "FIN DES TRAITEMENTS" + endC)

    # Mise à jour du log
    ending_event = "classificationLczSql() : Fin du traitement : "
    timeLine(path_time_log, ending_event)

    return 0

#############################################################################################################################
################################################## Mise en place du parser ##################################################
#############################################################################################################################

def main(gui=False):
    parser = argparse.ArgumentParser(prog = "Classification LCZ Cerema", description = "\
    Méthode opérationnelle de classification LCZ à partir de données satellite. \n\
    Exemple : python3 -m ClassificationLczOperational -in  /mnt/RAM_disk/LCZ/segmentation_urbaine.shp \n\
                                                      -hre /mnt/RAM_disk/LCZ/indicateur_HRE.shp \n\
                                                      -ocs /mnt/RAM_disk/LCZ/indicateurs_OCS.shp \n\
                                                      -out /mnt/RAM_disk/LCZ/classification_LCZ.shp")

    parser.add_argument("-in", "--input_division", default="", type=str, required=True, help="Input morphological division vector file.")
    parser.add_argument("-hre", "--input_hre", default="", type=str, required=True, help="Input HRE indicator vector file.")
    parser.add_argument("-ocs", "--input_ocs", default="", type=str, required=True, help="Input OCS indicators vector file.")
    parser.add_argument("-out", "--output_lcz", default="", type=str, required=True, help="Output LCZ classification vector file.")
    parser.add_argument("-id", "--id_field", default="id", type=str, required=False, help="Name of the ID field in the input morphological division vector file. Default: id.")
    parser.add_argument("-epsg", "--epsg", default=2154, type=int, required=False, help="Projection of the output file. Default: 2154.")
    parser.add_argument("-vef", "--format_vector", default="ESRI Shapefile", type=str, required=False, help="Format of vector files. Default: ESRI Shapefile.")
    parser.add_argument("-pgh", "--postgis_ip_host", default="localhost", type=str, required=False, help="PostGIS server name or IP adress. Default: localhost.")
    parser.add_argument("-pgp", "--postgis_num_port", default=5432, type=int, required=False, help="PostGIS port number. Default: 5432.")
    parser.add_argument("-pgu", "--postgis_user_name", default="postgres", type=str, required=False, help="PostGIS user name. Default: postgres.")
    parser.add_argument("-pgw", "--postgis_password", default="postgres", type=str, required=False, help="PostGIS user password. Default: postgres.")
    parser.add_argument("-pgd", "--postgis_database_name", default="lcz_db", type=str, required=False, help="PostGIS database name. Default: lcz_db.")
    parser.add_argument("-pgs", "--postgis_schema_name", default="public", type=str, required=False, help="PostGIS schema name. Default: public.")
    parser.add_argument("-pge", "--postgis_encoding", default="UTF-8", type=str, required=False, help="PostGIS encoding for vector import. Default: UTF-8.")
    parser.add_argument("-log", "--path_time_log", default="", type=str, required=False, help="Option: Name of log. Default, no log file.")
    parser.add_argument("-sav", "--save_results_intermediate", action="store_true", default=False, required=False, help="Option: Save intermediate result after the process. Default, False.")
    parser.add_argument("-now", "--overwrite", action="store_false", default=True, required=False, help="Option: Overwrite files with same names. Default, True.")
    parser.add_argument("-debug", "--debug", default=3, type=int, required=False, help="Option: Value of level debug trace. Default, 3.")
    args = displayIHM(gui, parser)

    # Récupération des fichiers d'entrée
    if args.input_division != None:
        input_division = args.input_division
        if not os.path.isfile(input_division):
            raise NameError (cyan + "ClassificationLczOperational: " + bold + red  + "File %s not exists (input_division)." % input_division + endC)
    if args.input_hre != None:
        input_hre = args.input_hre
        if not os.path.isfile(input_hre):
            raise NameError (cyan + "ClassificationLczOperational: " + bold + red  + "File %s not exists (input_hre)." % input_hre + endC)
    if args.input_ocs != None:
        input_ocs = args.input_ocs
        if not os.path.isfile(input_ocs):
            raise NameError (cyan + "ClassificationLczOperational: " + bold + red  + "File %s not exists (input_ocs)." % input_ocs + endC)

    # Récupération du fichier de sortie
    if args.output_lcz != None:
        output_lcz = args.output_lcz

    # Récupération du paramètre ID
    if args.id_field != None:
        id_field = args.id_field

    # Récupération des paramètres fichiers
    if args.epsg != None:
        epsg = args.epsg
    if args.format_vector != None:
        format_vector = args.format_vector

    # Récupération des paramètres PostGIS
    if args.postgis_ip_host != None:
        postgis_ip_host = args.postgis_ip_host
    if args.postgis_num_port != None:
        postgis_num_port = args.postgis_num_port
    if args.postgis_user_name != None:
        postgis_user_name = args.postgis_user_name
    if args.postgis_password != None:
        postgis_password = args.postgis_password
    if args.postgis_database_name != None:
        postgis_database_name = args.postgis_database_name
    if args.postgis_schema_name != None:
        postgis_schema_name = args.postgis_schema_name
    if args.postgis_encoding != None:
        postgis_encoding = args.postgis_encoding

    # Récupération des paramètres généraux
    if args.path_time_log != None:
        path_time_log = args.path_time_log
    if args.save_results_intermediate != None:
        save_results_intermediate = args.save_results_intermediate
    if args.overwrite != None:
        overwrite = args.overwrite
    if args.debug != None:
        global debug
        debug = args.debug

    if os.path.isfile(output_lcz) and not overwrite:
        raise NameError (cyan + "ClassificationLczOperational: " + bold + red  + "File %s already exists, and overwrite is not activated." % output_lcz + endC)

    if debug >= 3:
        print(bold + green + "Classification LCZ Cerema - Variables dans le parser :" + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "input_division : " + str(input_division) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "input_hre : " + str(input_hre) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "input_ocs : " + str(input_ocs) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "output_lcz : " + str(output_lcz) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "id_field : " + str(id_field) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "epsg : " + str(epsg) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_ip_host : " + str(postgis_ip_host) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_num_port : " + str(postgis_num_port) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_user_name : " + str(postgis_user_name) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_password : " + str(postgis_password) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_database_name : " + str(postgis_database_name) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_schema_name : " + str(postgis_schema_name) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "postgis_encoding : " + str(postgis_encoding) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "overwrite : " + str(overwrite) + endC)
        print(cyan + "    ClassificationLczOperational : " + endC + "debug : " + str(debug) + endC)

    # Création du dossier de sortie, s'il n'existe pas
    if not os.path.isdir(os.path.dirname(output_lcz)):
        os.makedirs(os.path.dirname(output_lcz))

    # EXECUTION DES FONCTIONS
    classificationLczSql(input_division, input_hre, input_ocs, output_lcz, id_field, epsg, format_vector, postgis_ip_host, postgis_num_port, postgis_user_name, postgis_password, postgis_database_name, postgis_schema_name, postgis_encoding, path_time_log, save_results_intermediate, overwrite)

if __name__ == "__main__":
    main(gui=False)

